# -*- coding: utf-8 -*-
"""
Адвентист — СТАДИЯ 2: LLM-стойка над кандидатами из MV adventist_net.

Раскладка (как у срач-детектора):
  SQL (adventist_net.sql) -> дешёвый recall-нэт: 457 авторов, кто СИСТЕМАТИЧЕСКИ
                             называет разрабов (порог >=10 dev-постов).
  LLM (тут)               -> точность: читает <=20 dev-постов автора и решает,
                             у него УСТОЙЧИВЫЙ pro-dev тон (похвала/защита/доверие)
                             или это критик/нейтрал.

Механика (зафиксировано в обсуждении):
  - «pro-dev тон» = ЛЮБОЕ про-разрабское: защита от хейтеров ИЛИ похвала/
    благодарность/доверие/оптимизм. Не только контра оппоненту.
  - adventist=true ТОЛЬКО при устойчивом pro-перекосе (pro заметно > anti),
    не за 1 добрый пост. Нейтральные упоминания в перекос не идут.
  - КАП <=20 постов/автора (случайная выборка по всей истории) = потолок цены.
  - Модель сама помечает каждый пост pro/anti/neutral -> прозрачный вердикт.

Безопасность денег: печатает цену модели, спрашивает подтверждение, стоп по
BUDGET_USD. Флаг --limit N — прогнать только N авторов (дешёвая проба формата).

Запуск:
  python adventist_llm.py --limit 5     # проба на 5 авторах
  python adventist_llm.py               # полный прогон (спросит подтверждение)
"""
import os
import sys
import json
import argparse

import psycopg
import requests
from dotenv import load_dotenv

# Консоль Windows часто cp1251/cp866 — ники с иероглифами/эмодзи роняют print.
# Печатаем в utf-8 с заменой непечатаемого, чтобы прогон не падал на выводе.
try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

load_dotenv(os.path.join(os.path.dirname(__file__), ".env"))

AI_KEY = os.getenv("AI_KEY")
if not AI_KEY:
    raise RuntimeError("AI_KEY не задан в .env")

DSN = "host=localhost port=5432 dbname=forum_statistic user=postgres password=postgres"
MODEL_HINT = "gemini-2.5-flash-lite"   # реальный slug ищем в /models, не хардкодим
POSTS_PER_AUTHOR = 20                  # КАП постов на автора (= потолок цены)
MAX_CHARS_PER_POST = 500
BUDGET_USD = 1.00                      # стоп; ожидаемая цена ~центы, это подушка
CONFIDENCE_MIN = 0.60                  # порог отсечки в финальном отчёте

# Лексикон dev-упоминаний — ТОЧНАЯ КОПИЯ WHERE из adventist_net.sql.
# Держать синхронно: тут выбираем те же посты, что попали в нэт.
# ВАЖНО: границы слова \m/\y в этой БД не работают (C-locale) — плейн-подстрока.
DEV_LEXICON_SQL = """
    text_clean ~* 'разраб'
 OR text_clean ~* 'картодел'
 OR text_clean ~* 'оружейник'
 OR text_clean ~* 'моделлер'
 OR text_clean ~* 'девелопер'
 OR (text_clean ~* 'gaijin'   AND text_clean !~* 'gaijin\\.net')
 OR (text_clean ~* 'darkflow' AND text_clean !~* 'darkflow.*\\.(net|com|io)')
"""

DDL_RESULT = """
CREATE TABLE IF NOT EXISTS adventist_result (
    author_id   integer PRIMARY KEY,
    username    text,
    adventist   boolean NOT NULL,
    confidence  real    NOT NULL,
    pro         smallint,
    anti        smallint,
    neutral     smallint,
    evidence    text,
    dev_posts   integer,          -- сколько всего dev-постов у автора (из нэта)
    seen        smallint          -- сколько постов реально показали модели (<=КАП)
);
"""

SYSTEM_PROMPT = """Ты классифицируешь отношение автора русскоязычного форума игры Enlisted к \
РАЗРАБОТЧИКАМ игры (студия Darkflow, издатель Gaijin). Тебе дают до 20 постов ОДНОГО \
автора, где он упоминает разрабов.

Пометь КАЖДЫЙ пост:
  pro     — защищает разрабов от критики, ИЛИ хвалит/благодарит/выражает доверие,
            лояльность, оптимизм к разрабам;
  anti    — критикует, претензии, сарказм, обвинения в адрес разрабов;
  neutral — просто упоминает разрабов без оценки («разрабы добавили карту»).

РАЗДЕЛЯЙ ОТНОШЕНИЕ К ИГРЕ И К РАЗРАБАМ. Засчитывается ТОЛЬКО тон к самим \
РАЗРАБОТЧИКАМ (людям/студии). Любовь к игре, надежда на проект, лояльность к \
контенту — это НЕ pro:
  - «обожаю эту игру», «играю вопреки тому что делают разрабы», «надеюсь проект \
    не загнётся» -> НЕ pro (это про игру, часто ДАЖЕ вопреки разрабам);
  - «разочаровываюсь в подходе разработки», «разрабы всё сломали» -> anti;
  - «спасибо разработчикам», «разрабы молодцы», «доверяю их решениям», «не слушайте \
    хейтеров, разрабы правы» -> pro.
Если хвалят игру, но НЕ разрабов — neutral. Если хвалят игру, НО при этом ругают \
разрабов — anti.

Затем вердикт по автору: adventist=true ТОЛЬКО если у него УСТОЙЧИВЫЙ перекос в pro \
(pro заметно больше anti — это линия поведения, а не один добрый пост). Нейтральные \
в перекос не считаются. Критиков и нейтралов -> adventist=false.

Верни РОВНО одну JSON-строку, без текста вокруг:
{"author_id":<int>,"adventist":<bool>,"confidence":<0..1>,"pro":<int>,"anti":<int>,"neutral":<int>,"evidence":["<цитата1>","<цитата2>","<цитата3>"]}

evidence — 2-3 РЕАЛЬНЫЕ цитаты автора, ДОКАЗЫВАЮЩИЕ вердикт: если adventist=true —
именно PRO-посты (похвала/защита/доверие), НЕ anti; если false — самые показательные
anti/нейтральные. Цитаты дословные, короткие. author_id возьми из шапки блока."""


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
    matches.sort(key=lambda m: len(m["id"]))   # короче slug = канонический
    chosen = matches[0]
    price_in = float(chosen["pricing"]["prompt"]) * 1_000_000
    price_out = float(chosen["pricing"]["completion"]) * 1_000_000
    print(f"Модель: {chosen['id']}  (вход ${price_in:.3f}/1M, выход ${price_out:.3f}/1M)")
    return chosen["id"], price_in, price_out


def fetch_candidates(conn, limit=None):
    """Авторы из нэта + их <=КАП dev-постов (случайная выборка по истории)."""
    with conn.cursor() as c:
        q = "SELECT author_id, username, dev_posts FROM adventist_net ORDER BY dev_posts DESC"
        if limit:
            q += f" LIMIT {int(limit)}"
        c.execute(q)
        authors = c.fetchall()

    candidates = []
    with conn.cursor() as c:
        for author_id, username, dev_posts in authors:
            c.execute(
                f"""
                SELECT text_clean, created_at
                FROM posts
                WHERE author_id = %s AND text_clean IS NOT NULL
                  AND ({DEV_LEXICON_SQL})
                ORDER BY random()
                LIMIT %s
                """,
                (author_id, POSTS_PER_AUTHOR),
            )
            posts = c.fetchall()
            candidates.append((author_id, username, dev_posts, posts))
    return candidates


def build_user_block(author_id, username, posts):
    header = f"##### AUTHOR {author_id} {username}"
    lines = [header]
    for i, (text, created_at) in enumerate(posts, 1):
        day = created_at.strftime("%Y-%m-%d") if created_at else "????-??-??"
        clean = " ".join((text or "").split())[:MAX_CHARS_PER_POST]
        lines.append(f"#{i} [{day}] {clean}")
    return "\n".join(lines)


def call_model(model_slug, user_block):
    resp = requests.post(
        "https://openrouter.ai/api/v1/chat/completions",
        headers={"Authorization": f"Bearer {AI_KEY}"},
        json={
            "model": model_slug,
            "messages": [
                {"role": "system", "content": SYSTEM_PROMPT},
                {"role": "user", "content": user_block},
            ],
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
        print(f"    [WARN] невалидный JSON ({e}), автор пропущен. raw: {content[:200]!r}")
        verdict = None
    return verdict, usage


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--limit", type=int, default=None, help="прогнать только N авторов (проба)")
    args = ap.parse_args()

    model_slug, price_in, price_out = resolve_model_slug()

    conn = psycopg.connect(DSN)
    with conn.cursor() as c:
        c.execute(DDL_RESULT)
    conn.commit()

    candidates = fetch_candidates(conn, limit=args.limit)
    if not candidates:
        raise RuntimeError("adventist_net пуста — MV не создана/не REFRESH'нута?")

    print(f"Кандидатов к прогону: {len(candidates)} (кап {POSTS_PER_AUTHOR} постов/автор)")
    if input("Продолжить и потратить реальные деньги? [y/N] ").strip().lower() != "y":
        print("Отменено.")
        return

    spent = 0.0
    adventists = 0
    with conn.cursor() as wc:
        for author_id, username, dev_posts, posts in candidates:
            if spent >= BUDGET_USD:
                print(f"Бюджет ${BUDGET_USD} исчерпан, стоп.")
                break
            if not posts:
                continue

            block = build_user_block(author_id, username, posts)
            verdict, usage = call_model(model_slug, block)
            spent += (usage.get("prompt_tokens", 0) * price_in
                      + usage.get("completion_tokens", 0) * price_out) / 1_000_000
            if verdict is None:
                continue

            is_adv = bool(verdict.get("adventist"))
            conf = float(verdict.get("confidence", 0.0))
            adventists += int(is_adv and conf >= CONFIDENCE_MIN)
            # evidence теперь список цитат — сериализуем в JSON-текст (колонка text).
            ev = verdict.get("evidence")
            ev = json.dumps(ev, ensure_ascii=False) if isinstance(ev, (list, dict)) else ev
            wc.execute(
                """
                INSERT INTO adventist_result
                    (author_id, username, adventist, confidence, pro, anti, neutral,
                     evidence, dev_posts, seen)
                VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
                ON CONFLICT (author_id) DO UPDATE SET
                    adventist=EXCLUDED.adventist, confidence=EXCLUDED.confidence,
                    pro=EXCLUDED.pro, anti=EXCLUDED.anti, neutral=EXCLUDED.neutral,
                    evidence=EXCLUDED.evidence, seen=EXCLUDED.seen
                """,
                (author_id, username, is_adv, conf,
                 verdict.get("pro"), verdict.get("anti"), verdict.get("neutral"),
                 ev, dev_posts, len(posts)),
            )
            conn.commit()

            mark = "✓ADVENTIST" if (is_adv and conf >= CONFIDENCE_MIN) else "         ·"
            print(f"  {mark} {username:<20} conf={conf:.2f} "
                  f"pro/anti/neu={verdict.get('pro')}/{verdict.get('anti')}/{verdict.get('neutral')} "
                  f"| ${spent:.4f}")

    print(f"\nГотово. Потрачено ~${spent:.4f}. Адвентистов (conf>={CONFIDENCE_MIN}): {adventists}")
    print("Смотреть: SELECT username, confidence, pro, anti, evidence "
          "FROM adventist_result WHERE adventist AND confidence >= "
          f"{CONFIDENCE_MIN} ORDER BY confidence DESC;")
    conn.close()


if __name__ == "__main__":
    main()
