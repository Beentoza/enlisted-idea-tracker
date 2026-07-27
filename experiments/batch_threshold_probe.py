"""Где рвётся батч на ячейках релиза 1 (<=150 постов).

ЗАЧЕМ. Потолок «500 постов на запрос» замерен на старом промпте и на старом коде.
Прямой замер 27.07 показал, что боевой промпт на 6 ячейках / 794 постах вернул ОДНУ
ячейку из шести, а три из шести ушли в 100% neutral. При этом текущий бюджет
GEMINI_TOKENS_OUTPUT=18000 набивает в батч ~14 ячеек (~1400 постов) — то есть бой
работает далеко за краем.

Здесь батч наращивается по ступеням и на каждой проверяется:
    вернулось     — сколько ячеек пришло вообще (залипание = пришла одна);
    потеряно      — постов не вернулось (count in == out);
    выдумано      — post_id, которых не отправляли;
    всё-neutral   — ячейки, где ВСЕ посты neutral (схлопывание тона).

Ячейки берутся только <=150 постов, детерминированно по id, в БД ничего не пишется.

    .venv\\Scripts\\python.exe -u -m experiments.batch_threshold_probe
    .venv\\Scripts\\python.exe -u -m experiments.batch_threshold_probe --prompt prompt_new6.txt
"""
import argparse
import json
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
MODEL = "models/gemini-3.1-flash-lite"
STEPS = [2, 4, 6, 10, 14]        # сколько ячеек в запросе
MAX_POSTS = 150

pick_sql = text("""
    SELECT DISTINCT ON (am.author_id) am.id, am.author_id, am.year_month, am.post_count
    FROM author_month am
    WHERE am.post_count BETWEEN 60 AND :maxp
    ORDER BY am.author_id, am.id
""")
posts_sql = text("""
    SELECT forum_post_id, text_clean FROM post_tag
    WHERE author_id = :a AND created_at >= :m AND created_at < :m + interval '1 month'
    ORDER BY created_at
""")


def load_cells(n):
    cells = []
    with engine.connect() as conn:
        for row in conn.execute(pick_sql, {"maxp": MAX_POSTS}).all():
            if len(cells) >= n:
                break
            posts = conn.execute(posts_sql, {"a": row.author_id, "m": row.year_month}).all()
            if not posts:
                continue
            cells.append({"cell_id": len(cells) + 1, "post_count": row.post_count,
                          "posts": [{"post_id": p, "text": t or ""} for p, t in posts]})
    return cells


def ask(cells, prompt):
    config = types.GenerateContentConfig(
        system_instruction=prompt, temperature=0,
        response_mime_type="application/json", response_schema=BatchSummary,
        thinking_config=types.ThinkingConfig(thinking_budget=0))
    payload = [{"cell_id": c["cell_id"], "posts": c["posts"]} for c in cells]
    for _ in range(5):
        try:
            resp = client.models.generate_content(model=MODEL, contents=serialize(payload), config=config)
        except (httpx.HTTPError, errors.APIError) as error:
            print(f"    {type(error).__name__} -> sleep 40", flush=True)
            time.sleep(40)
            continue
        usage = resp.usage_metadata
        try:
            return json.loads(resp.text)["cells"], usage
        except (json.JSONDecodeError, KeyError, TypeError):
            print("    плохой JSON -> ретрай", flush=True)
            time.sleep(10)
            continue
    return None, None


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--prompt", default="prompt.txt", help="имя файла промпта в LLM_posts/")
    ap.add_argument("--steps", help="ступени через запятую, напр. 7,8,9")
    args = ap.parse_args()
    if args.steps:
        STEPS[:] = [int(x) for x in args.steps.split(",")]
    prompt = (PROD / args.prompt).read_text(encoding="utf-8")

    pool = load_cells(max(STEPS))
    print(f"промпт: {args.prompt}")
    print(f"пул: {len(pool)} ячеек <=150 постов "
          f"({min(c['post_count'] for c in pool)}..{max(c['post_count'] for c in pool)} постов)\n")

    print(f"{'ячеек':>6}{'постов':>8}{'вернулось':>11}{'потеряно':>10}{'выдумано':>10}"
          f"{'всё-neutral':>13}{'out токенов':>13}")
    for n in STEPS:
        if n > len(pool):
            break
        batch = pool[:n]
        n_posts = sum(len(c["posts"]) for c in batch)
        got, usage = ask(batch, prompt)
        if got is None:
            print(f"{n:>6}{n_posts:>8}   ОТВЕТА НЕТ")
            continue
        by_id = {}
        for cell in got:
            by_id.setdefault(cell.get("cell_id"), cell)
        lost = invented = all_neutral = 0
        for cell in batch:
            answer = by_id.get(cell["cell_id"])
            sent = {p["post_id"] for p in cell["posts"]}
            if answer is None:
                lost += len(sent)
                continue
            posts = answer.get("posts") or []
            gotten = {p.get("post_id") for p in posts}
            lost += len(sent - gotten)
            invented += len(gotten - sent)
            tones = [p.get("tone") for p in posts]
            if tones and all(t == "neutral" for t in tones):
                all_neutral += 1
        out_tok = usage.candidates_token_count if usage else 0
        flag = "  <-- РВЁТСЯ" if len(by_id) < n or lost > n_posts * 0.06 else ""
        print(f"{n:>6}{n_posts:>8}{len(by_id):>11}{lost:>10}{invented:>10}"
              f"{all_neutral:>13}{out_tok:>13}{flag}")
        time.sleep(15)

    print("\nвернулось < ячеек = залипание (модель пишет часть и останавливается).")
    print("потеряно > 6% = partition_cells забракует ячейку целиком.")
    print("всё-neutral = ячейки, где ВСЕ посты получили neutral.")


if __name__ == "__main__":
    main()
