"""Тестовый прогон LLM-верификации детектора срача (OpenRouter, gemini-2.5-flash-lite).

Кандидаты берутся не топ-N (там детектор почти наверняка прав — не тест, а
самообман), а СТРАТИФИЦИРОВАННАЯ выборка по децилям hotness_score из мат.
представления `hotness` — интересны как раз пограничные случаи в середине
распределения, где код может путать диалог с конфликтом.

Единица анализа — ОКНО постов, не тема целиком. Тема "срач или нет" одним
флагом на весь тред ломается в обе стороны: короткая вспышка в спокойной
теме красит всех её участников, а вспышка вне показанного модели куска текста
(в середине длинного треда) вообще теряется. Поэтому длинные треды режутся на
перекрывающиеся окна (WINDOW_POSTS постов, шаг WINDOW_STRIDE), каждое окно
модель судит независимо и вслепую (без hotness_score, чтобы не подсказывать),
по тем же 6 сигналам, что и детектор (масштаб вовлечения, скорость, рост
длины реплик, асимметрия лайков, модерация, закрытие темы). Итог по теме —
доля окон, помеченных как срач, плюс сами диапазоны постов — а не один
бинарный вердикт на весь тред. hotness_score кладём в результат уже после
ответов модели — чтобы сравнить независимо.

Перед тратой денег скрипт печатает выбранную модель+цену и спрашивает подтверждение.
Останавливается сам при приближении к BUDGET_USD.

Запуск:  .\\.venv\\Scripts\\python.exe test_srach_llm.py
"""
import json
import os
import sys
import time

import requests

# запуск из подпапки tests/: добавляем корень проекта в sys.path, чтобы
# резолвились database.* и соседние корневые модули
_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, _ROOT)

sys.stdout.reconfigure(encoding="utf-8")
from dotenv import load_dotenv
from sqlalchemy import select, text

from database.uow import UnitOfWork
from database.models.Posts import Post
from database.models.Topics import Topic
from database.models.Users import User

load_dotenv()

AI_KEY = os.getenv("AI_KEY")
if not AI_KEY:
    raise RuntimeError("AI_KEY не задан в .env")

MODEL_HINT = "gemini-2.5-flash-lite"  # ищем реальный slug в /models, руками не хардкодим
WINDOW_POSTS = 60    # постов в одном окне на суд модели
WINDOW_STRIDE = 40   # шаг окна (20 постов перекрытия, чтобы не резать разговор ровно на границе)
MAX_CHARS_PER_POST = 600
BUDGET_USD = 1.90          # стоп чуть ниже $2, чтобы не упереться в лимит на середине треда

N_BUCKETS = 10     # децили по hotness_score
PER_BUCKET = 3      # тредов из каждого дециля -> ~30 кандидатов на весь диапазон


def get_candidate_topics(session):
    rows = session.execute(
        text("""
            WITH bucketed AS (
                SELECT topic_id, hotness_score,
                       ntile(:n_buckets) OVER (ORDER BY hotness_score DESC) AS bucket
                FROM hotness
            ), ranked AS (
                SELECT topic_id, hotness_score, bucket,
                       row_number() OVER (PARTITION BY bucket ORDER BY random()) AS rn
                FROM bucketed
            )
            SELECT topic_id, hotness_score FROM ranked
            WHERE rn <= :per_bucket
            ORDER BY hotness_score DESC
        """),
        {"n_buckets": N_BUCKETS, "per_bucket": PER_BUCKET},
    ).all()
    return [(r.topic_id, r.hotness_score) for r in rows]


def resolve_model_slug():
    resp = requests.get(
        "https://openrouter.ai/api/v1/models",
        headers={"Authorization": f"Bearer {AI_KEY}"},
        timeout=30,
    )
    resp.raise_for_status()
    matches = [m for m in resp.json()["data"] if MODEL_HINT in m["id"] and "gemma" not in m["id"]]
    if not matches:
        raise RuntimeError(f"Не нашёл модель по подстроке '{MODEL_HINT}' в /models")
    matches.sort(key=lambda m: len(m["id"]))  # короче slug = обычно канонический, без preview-суффиксов
    chosen = matches[0]
    price_in = float(chosen["pricing"]["prompt"]) * 1_000_000
    price_out = float(chosen["pricing"]["completion"]) * 1_000_000
    print(f"Модель: {chosen['id']}  (вход ${price_in:.3f}/1M, выход ${price_out:.3f}/1M)")
    return chosen["id"], price_in, price_out


def _row_to_post(p, username):
    return {
        "n": p.post_number,
        "author": username or f"user_{p.author_user_id}",
        "reply_to": p.reply_to_post_number,
        "likes": p.like_count,
        "created_at": p.created_at.isoformat() if p.created_at else None,
        "text": (p.text_clean or "")[:MAX_CHARS_PER_POST],
    }


def fetch_topic(session, topic_id):
    """Все посты темы целиком, по порядку. Резка на окна — отдельным шагом
    (chunk_posts), тут просто источник данных."""
    topic = session.execute(select(Topic).where(Topic.topic_id == topic_id)).scalar_one()
    rows = session.execute(
        select(Post, User.username)
        .join(User, Post.author_id == User.id, isouter=True)
        .where(Post.topic_id == topic_id)
        .order_by(Post.post_number)
    ).all()
    posts = [_row_to_post(p, username) for p, username in rows]
    return topic.title, posts


def chunk_posts(posts, window_size=WINDOW_POSTS, stride=WINDOW_STRIDE):
    """Режет посты темы на перекрывающиеся окна. Короткий тред (<= window_size)
    даёт одно окно — весь тред целиком, ничего не потеряно. Длинный — несколько
    окон с нахлёстом (stride < window_size), так что каждый пост виден хотя бы
    одному окну и разговор не рвётся ровно на границе."""
    n = len(posts)
    if n <= window_size:
        return [posts]
    windows = []
    start = 0
    while start < n:
        end = min(start + window_size, n)
        windows.append(posts[start:end])
        if end == n:
            break
        start += stride
    return windows


PROMPT_TEMPLATE = """You are verifying a code-based "hot thread" (flame war / срач) detector for a
Russian-language forum about the game Enlisted. The detector uses 6 signals: scale of
engagement (multiple reply chains, 5+ participants), reply speed (minutes, not hours),
reply length growth over the thread, like-count asymmetry between the two "sides" of
the argument, moderation (a moderator warned, deleted a post, or clarified rules), and
whether the topic was closed by a moderator.

IMPORTANT: an ordinary crowded discussion is NOT a flame war if people are just having
a friendly exchange (trap example: two users politely going back and forth in a long
question-answer chain — that's a conversation, not a conflict). You do NOT have access
to the detector's own score — judge purely from the thread text below. Forum moderation
auto-bans posts with direct insults or profanity, so the harshest thing you will see in
the text is sarcasm, indirect jabs, or trolling — do not require explicit rudeness to
call something a flame war. Censored profanity shows up as a literal repeated placeholder
phrase in the text (Russian: "маты запрещены", lit. "swearing forbidden") — treat a post
full of these placeholders as strong evidence of anger, not as empty/meaningless content.

REQUIRE SUSTAINED CONFLICT, not a single friction point. A one-off sarcastic jab that gets
a light reply and then gets resolved, dropped, or joked away within 1-2 exchanges is NOT a
flame war — do not flag it (trap example: someone complains a joke was inconsistent, gets
a snarky one-liner back, the original poster immediately fixes it and everyone moves on —
that is normal forum friction, not srach). Real srach needs escalation across 3+ exchanges
of mutual hostility that does NOT quickly de-escalate, OR real moderator action (warning,
deletion, topic closure) tied to the conflict.

Most threads are NOT uniformly hostile even when a real conflict exists somewhere in them —
identify EXACTLY which posts and which authors are part of the conflict, not just whether
the window as a whole contains one. Someone posting calmly elsewhere in the same window
about an unrelated sub-topic is NOT a participant of the srach.

STRICT EVIDENCE RULE for conflict_authors: you may list an author ONLY if you can cite at
least one post NUMBER, AUTHORED BY THAT SPECIFIC PERSON, that itself shows hostility
(sarcasm, mockery, insult, dismissiveness) directed at another participant. Explaining
game mechanics, answering a question factually, or posting neutral information is NEVER
hostility, no matter how heated the surrounding window is — do not include such a person
even if they post frequently or are a prominent/well-known account. Being replied to
hostilely by someone else does not make YOU a conflict participant unless you also fired
back. If you cannot point to a specific hostile post by that exact author, leave them out.

Topic: "{title}"
{window_note}
Posts (number, author, replying to, likes, timestamp, text — text is in Russian):
{posts_block}

Answer STRICTLY as JSON, no markdown wrapper:
{{
  "is_srach": true/false,
  "confidence": 0-100,
  "signals_present": ["scale"|"speed"|"length_growth"|"like_asymmetry"|"moderation"|"closed", ...],
  "conflict_posts": [post numbers actually part of the conflict, empty if is_srach is false],
  "conflict_authors": [
    {{"author": "username", "evidence_posts": [post numbers BY THIS AUTHOR showing hostility]}}
  ],
  "reasoning": "1-2 sentences, in English, why"
}}
"""


def build_prompt(title, window_posts, total_posts, n_windows):
    window_note = ""
    if n_windows > 1:
        first_n, last_n = window_posts[0]["n"], window_posts[-1]["n"]
        window_note = (
            f'\nNOTE: this is a partial excerpt (posts #{first_n}-#{last_n}) of a longer '
            f"thread with {total_posts} posts total. You cannot see what happens outside "
            f"this range — judge only the conflict level within this excerpt.\n"
        )
    posts_block = "\n".join(
        f"#{p['n']} {p['author']} → отвечает #{p['reply_to']} | {p['likes']}👍 | {p['created_at']}\n{p['text']}"
        for p in window_posts
    )
    return PROMPT_TEMPLATE.format(title=title, window_note=window_note, posts_block=posts_block)


def call_model(model_slug, prompt):
    resp = requests.post(
        "https://openrouter.ai/api/v1/chat/completions",
        headers={"Authorization": f"Bearer {AI_KEY}"},
        json={
            "model": model_slug,
            "messages": [{"role": "user", "content": prompt}],
            "response_format": {"type": "json_object"},
            "temperature": 0,
        },
        timeout=60,
    )
    resp.raise_for_status()
    data = resp.json()
    usage = data.get("usage", {})
    content = data["choices"][0]["message"]["content"]
    try:
        verdict = json.loads(content)
    except json.JSONDecodeError as e:
        print(f"    [WARN] невалидный JSON от модели ({e}), окно пропущено. raw: {content[:300]!r}")
        verdict = None
    return verdict, usage


def main():
    model_slug, price_in, price_out = resolve_model_slug()

    with UnitOfWork() as uow:
        candidates = get_candidate_topics(uow.session)
    if not candidates:
        raise RuntimeError("hotness пуста или недоступна — mat. view нужно REFRESH?")

    print(f"Кандидатов: {len(candidates)} (по {PER_BUCKET} из {N_BUCKETS} децилей hotness_score)")
    if input("Продолжить и потратить реальные деньги? [y/N] ").strip().lower() != "y":
        print("Отменено.")
        return

    results = []
    spent = 0.0
    budget_hit = False
    with UnitOfWork() as uow:
        for topic_id, hotness_score in candidates:
            if budget_hit:
                break
            title, posts = fetch_topic(uow.session, topic_id)
            if not posts:
                print(f"  {topic_id}: постов не нашлось, пропуск")
                continue
            windows = chunk_posts(posts)
            print(f"  {topic_id} [{title[:40]}] hotness={hotness_score:.2f}, {len(posts)} постов, {len(windows)} окон")

            window_results = []
            for w in windows:
                if spent >= BUDGET_USD:
                    print(f"    Бюджет ${BUDGET_USD} исчерпан, останавливаюсь на {topic_id}")
                    budget_hit = True
                    break
                prompt = build_prompt(title, w, len(posts), len(windows))
                verdict, usage = call_model(model_slug, prompt)
                cost = (
                    usage.get("prompt_tokens", 0) * price_in
                    + usage.get("completion_tokens", 0) * price_out
                ) / 1_000_000
                spent += cost
                window_results.append({
                    "post_range": [w[0]["n"], w[-1]["n"]],
                    **verdict,
                })
                conflict_authors = verdict.get("conflict_authors") or []
                authors = ", ".join(
                    f"{a.get('author')}({','.join(str(n) for n in a.get('evidence_posts') or [])})"
                    for a in conflict_authors
                )
                if verdict.get("is_srach"):
                    print(
                        f"    окно #{w[0]['n']}-#{w[-1]['n']}: is_srach=True conf={verdict.get('confidence')} "
                        f"участники=[{authors}] (${cost:.5f}, итого ${spent:.4f})"
                    )
                elif len(windows) > 1:
                    print(
                        f"    окно #{w[0]['n']}-#{w[-1]['n']}: is_srach=False conf={verdict.get('confidence')} "
                        f"(${cost:.5f}, итого ${spent:.4f})"
                    )
                time.sleep(0.5)

            if not window_results:
                continue
            flagged = sum(1 for wr in window_results if wr.get("is_srach"))
            frac = flagged / len(window_results)
            any_srach = flagged > 0
            agree = "✓" if any_srach else "✗ РАСХОЖДЕНИЕ" if hotness_score > 3 else "-"
            print(
                f"    итог: {flagged}/{len(window_results)} окон-срач (доля {frac:.2f}) {agree} "
                f"(итого потрачено ${spent:.4f})"
            )
            results.append({
                "topic_id": topic_id,
                "title": title,
                "hotness_score": hotness_score,
                "n_posts": len(posts),
                "n_windows": len(window_results),
                "srach_window_fraction": frac,
                "any_srach": any_srach,
                "windows": window_results,
            })

    out_path = os.path.join(_ROOT, "test_results", "srach_llm_test_results.json")
    with open(out_path, "w", encoding="utf-8") as f:
        json.dump(results, f, ensure_ascii=False, indent=2)
    print(f"\nГотово. Потрачено ~${spent:.4f}. Результаты: {out_path}")


if __name__ == "__main__":
    main()
