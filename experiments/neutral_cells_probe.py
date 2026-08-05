"""Две ячейки, размеченные прошлым прогоном ЦЕЛИКОМ в neutral — прямая проверка.

Зачем отдельно: на синтетическом стенде (нарезка одного месяца) полное схлопывание
в neutral не воспроизводится ни у одной версии промпта. А эти две ячейки его дали,
и по ним есть ручной вывод:
    DracLT000 2021-10 — при чтении оказалась ЧЕСТНО нейтральной;
    Ополченец  2024-04 — с промахами: «Спасибо за ответ» -> friendly,
                         «ЗАНЕРФИТЕ ЭТУ ИМБУ УЖЕ!» -> mock_dev.

Отсюда проверка двусторонняя, и обе стороны обязательны:
    ловит ли правка АДРЕСНЫЕ теги там, где они есть (Ополченец),
    и не начинает ли она сыпать резкими там, где их нет (DracLT000).
Промпт, который просто чаще ставит не-neutral, провалит вторую половину.

В БД ничего не пишет. Запуск из корня проекта:
    .venv\\Scripts\\python.exe -m experiments.neutral_cells_probe cur new3
"""
import json
import re
import sys
import time
from collections import Counter
from pathlib import Path

import httpx
from google.genai import errors, types
from sqlalchemy import text

from database.factory import engine
from LLM_posts.LLM_requests import BatchSummary, client, serialize

sys.stdout.reconfigure(encoding="utf-8")

HERE = Path(__file__).resolve().parent
PROD = HERE.parent / "LLM_posts"
PROMPTS = {"cur": PROD / "prompt.txt", "new": PROD / "_archive" / "prompt_new.txt",
           "new2": PROD / "_archive" / "prompt_new2.txt", "new3": PROD / "_archive" / "prompt_new3.txt"}
MODEL = "models/gemini-3.1-flash-lite"

CELLS = [("DracLT000", "2021-10-01", "по чтению честно нейтральная"),
         ("Ополченец", "2024-04-01", "по чтению есть промахи")]

# опорные посты: что ручная проверка считает правильным ответом
PROBES = [(r"спасибо за ответ", "friendly"),
          (r"занерфите эту имбу", "mock_dev")]

posts_sql = text("""
    SELECT forum_post_id, text_clean FROM post_tag
    WHERE author_id = (SELECT id FROM users WHERE username = :n)
      AND created_at >= :m AND created_at < :m + interval '1 month'
    ORDER BY created_at
""")
posts_sql_by_id = text("""
    SELECT forum_post_id, text_clean FROM post_tag
    WHERE author_id = :a AND created_at >= :m AND created_at < :m + interval '1 month'
    ORDER BY created_at
""")


def load_cells():
    out = []
    with engine.connect() as conn:
        for i, (nick, month, note) in enumerate(CELLS, 1):
            rows = conn.execute(posts_sql, {"n": nick, "m": month}).all()
            out.append({"cell_id": i, "nick": nick, "month": month[:7], "note": note,
                        "posts": [{"post_id": p, "text": t or ""} for p, t in rows]})
    return out


def ask(cell, prompt):
    config = types.GenerateContentConfig(
        system_instruction=prompt, temperature=0,
        response_mime_type="application/json", response_schema=BatchSummary,
        thinking_config=types.ThinkingConfig(thinking_budget=0))
    payload = [{"cell_id": cell["cell_id"], "posts": cell["posts"]}]
    for _ in range(6):
        try:
            resp = client.models.generate_content(
                model=MODEL, contents=serialize(payload), config=config)
        except httpx.HTTPError:
            time.sleep(20)
            continue
        except errors.APIError as error:
            print(f"    APIError {getattr(error, 'code', None)} -> sleep 40")
            time.sleep(40)
            continue
        try:
            return json.loads(resp.text)["cells"][0]
        except (json.JSONDecodeError, KeyError, IndexError, TypeError):
            time.sleep(10)
            continue
    return None


def load_filler(n, lo, hi, exclude):
    """Ещё n ячеек похожего размера — чтобы собрать батч и проверить, не в нём ли
    причина схлопывания. Берутся детерминированно (по id), без записи в БД."""
    sql = text("""
        SELECT DISTINCT ON (am.author_id) am.id, am.author_id, u.username, am.year_month
        FROM author_month am JOIN users u ON u.id = am.author_id
        WHERE am.post_count BETWEEN :lo AND :hi AND u.username <> ALL(:ex)
        ORDER BY am.author_id, am.id
    """)
    out = []
    with engine.connect() as conn:
        rows = conn.execute(sql, {"lo": lo, "hi": hi, "ex": exclude}).all()
        for row in rows[:n]:
            posts = conn.execute(posts_sql_by_id,
                                 {"a": row.author_id, "m": row.year_month}).all()
            out.append({"cell_id": 100 + len(out), "nick": row.username,
                        "month": row.year_month.strftime("%Y-%m"), "note": "добивка батча",
                        "posts": [{"post_id": p, "text": t or ""} for p, t in posts]})
    return out


def ask_batch(cells, prompt):
    """Все ячейки ОДНИМ запросом — так их и получали в прогоне на шесть авторов."""
    config = types.GenerateContentConfig(
        system_instruction=prompt, temperature=0,
        response_mime_type="application/json", response_schema=BatchSummary,
        thinking_config=types.ThinkingConfig(thinking_budget=0))
    payload = [{"cell_id": c["cell_id"], "posts": c["posts"]} for c in cells]
    for _ in range(4):
        try:
            resp = client.models.generate_content(
                model=MODEL, contents=serialize(payload), config=config)
        except (httpx.HTTPError, errors.APIError) as error:
            print(f"    ошибка {type(error).__name__} -> sleep 40")
            time.sleep(40)
            continue
        try:
            return json.loads(resp.text)["cells"]
        except (json.JSONDecodeError, KeyError, TypeError):
            time.sleep(10)
            continue
    return []


def main():
    versions = [v for v in sys.argv[1:] if v in PROMPTS] or ["cur", "new3"]
    batch_mode = "--batch" in sys.argv
    cells = load_cells()
    if batch_mode:
        cells += load_filler(4, 100, 150, [n for n, _, _ in CELLS])
        print(f"батч из {len(cells)} ячеек, постов {sum(len(c['posts']) for c in cells)}")
        for version in versions:
            prompt = PROMPTS[version].read_text(encoding="utf-8")
            print(f"\n{'=' * 78}\n{version} — БАТЧ\n{'=' * 78}")
            got = {c.get("cell_id"): c for c in ask_batch(cells, prompt)}
            for cell in cells:
                answer = got.get(cell["cell_id"])
                if answer is None:
                    print(f"  {cell['nick']} {cell['month']}: НЕ ВЕРНУЛАСЬ")
                    continue
                posts = answer.get("posts") or []
                tones = Counter(p.get("tone") for p in posts)
                neu = tones.get("neutral", 0)
                flag = "  <-- ЦЕЛИКОМ NEUTRAL" if posts and neu == len(posts) else ""
                print(f"  {cell['nick']} {cell['month']}: вернулось {len(posts)}/{len(cell['posts'])}, "
                      f"neutral {neu}/{len(posts)} ({neu / max(len(posts), 1) * 100:.0f}%), "
                      f"тем {len(answer.get('themes') or [])}{flag}")
            time.sleep(15)
        return
    for cell in cells:
        print(f"{cell['nick']} {cell['month']}: {len(cell['posts'])} постов — {cell['note']}")

    by_text = {p["post_id"]: " ".join(p["text"].split()).lower()
               for c in cells for p in c["posts"]}

    for version in versions:
        prompt = PROMPTS[version].read_text(encoding="utf-8")
        print(f"\n{'=' * 78}\n{version}\n{'=' * 78}")
        for cell in cells:
            got = ask(cell, prompt)
            if not got:
                print(f"  {cell['nick']}: ответа нет")
                continue
            posts = got.get("posts") or []
            tones = Counter(p.get("tone") for p in posts)
            n = len(posts)
            neutral = tones.get("neutral", 0)
            print(f"\n  {cell['nick']} {cell['month']} — вернулось {n}/{len(cell['posts'])}, "
                  f"neutral {neutral}/{n} ({neutral / max(n, 1) * 100:.0f}%)")
            print(f"    тон: {', '.join(f'{t}={c}' for t, c in tones.most_common())}")
            print(f"    тем: {len(got.get('themes') or [])}")
            # опорные посты
            for pattern, expected in PROBES:
                for post in posts:
                    body = by_text.get(post["post_id"], "")
                    if re.search(pattern, body):
                        mark = "OK " if post.get("tone") == expected else "MISS"
                        print(f"    [{mark}] ждали {expected}, получили {post.get('tone')}: "
                              f"«{body[:70]}»")
            time.sleep(13)


if __name__ == "__main__":
    main()
