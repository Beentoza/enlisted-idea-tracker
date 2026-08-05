"""Второй проход раздельной схемы: ТОЛЬКО темы, сводка и привязка — без тона.

Первую половину уже замерили (experiments/tone_only_probe.py): вынос тона в
отдельный запрос поднял его в батче с 88.3 до 91.3 строго и срезал недобор с 11
до 6. Здесь проверяется вторая половина: становится ли ЛУЧШЕ ТЕМАМ, когда из
промпта убран тон.

Промпт — prompt_new6_notone.txt, это дословно new6 с вырезанными секциями тона
(11764 знака против 17215). Схема без поля tone. Стенды те же, что и раньше,
чтобы числа сравнивались с уже снятыми:

    gold  — 8 ячеек / 103 поста голдсета (соло и батч)
    real  — 6 реальных ячеек 101-150 постов, 2 повтора

    .venv\\Scripts\\python.exe -u -m experiments.themes_only_probe
    .venv\\Scripts\\python.exe -u -m experiments.themes_only_probe --stand real
"""
import argparse
import csv
import json
import statistics
import sys
import time
from collections import defaultdict
from pathlib import Path
from typing import Literal

import httpx
from google.genai import errors, types
from pydantic import BaseModel, Field
from sqlalchemy import text

from database.factory import engine
from LLM_posts.LLM_requests import client, serialize
from experiments import prompt_metrics as M

sys.stdout.reconfigure(encoding="utf-8")

HERE = Path(__file__).resolve().parent
PROD = HERE.parent / "LLM_posts"
MODEL = "models/gemini-3.1-flash-lite"
PAUSE = 13


class ThemeItem(BaseModel):
    id: int
    name: str


class PostTheme(BaseModel):
    post_id: int
    theme: int
    fit: Literal["core", "related", "none"]


class Cell(BaseModel):
    cell_id: int
    themes: list[ThemeItem] = Field(max_length=8)
    summary: str
    posts: list[PostTheme]


class Out(BaseModel):
    cells: list[Cell]


pick_sql = text("""
    SELECT DISTINCT ON (am.author_id) am.id, am.author_id, u.username,
           am.year_month, am.post_count
    FROM author_month am JOIN users u ON u.id = am.author_id
    WHERE am.post_count BETWEEN 101 AND 150
    ORDER BY am.author_id, am.id
""")
posts_sql = text("""
    SELECT forum_post_id, text_clean FROM post_tag
    WHERE author_id = :a AND created_at >= :m AND created_at < :m + interval '1 month'
    ORDER BY created_at
""")


def load_gold():
    cells = defaultdict(list)
    with (HERE / "goldset_manual.tsv").open(encoding="utf-8-sig", newline="") as f:
        for row in csv.DictReader(f, delimiter="\t"):
            cells[row["ячейка"]].append((int(row["post_id"]), row["текст"]))
    return [{"cell_id": i, "key": k, "posts": [{"post_id": p, "text": t} for p, t in v]}
            for i, (k, v) in enumerate(cells.items(), 1)]


def load_real(n=6):
    cells = []
    with engine.connect() as conn:
        for row in conn.execute(pick_sql).all()[:n]:
            posts = conn.execute(posts_sql, {"a": row.author_id, "m": row.year_month}).all()
            if posts:
                cells.append({"cell_id": len(cells) + 1,
                              "key": f"{row.username} {row.year_month:%Y-%m}",
                              "posts": [{"post_id": p, "text": t or ""} for p, t in posts]})
    return cells


def ask(cells, prompt):
    cfg = types.GenerateContentConfig(
        system_instruction=prompt, temperature=0,
        response_mime_type="application/json", response_schema=Out,
        thinking_config=types.ThinkingConfig(thinking_budget=0))
    payload = [{"cell_id": c["cell_id"], "posts": c["posts"]} for c in cells]
    for _ in range(5):
        try:
            resp = client.models.generate_content(model=MODEL, contents=serialize(payload), config=cfg)
        except (httpx.HTTPError, errors.APIError) as error:
            print(f"    {type(error).__name__} -> sleep 30", flush=True)
            time.sleep(30)
            continue
        try:
            return json.loads(resp.text)["cells"]
        except (json.JSONDecodeError, KeyError, TypeError):
            print("    плохой JSON -> ретрай", flush=True)
            time.sleep(10)
    return []


def measure(cells, prompt, label, batch=False):
    """score_cell ждёт поле tone — его тут нет, поэтому подставляем заглушку и
    смотрим только на метрики тем/привязки/сводки."""
    scores = []
    groups = [cells] if batch else [[c] for c in cells]
    for i, group in enumerate(groups, 1):
        got = ask(group, prompt)
        by_id = {}
        for cell in got:
            by_id.setdefault(cell.get("cell_id"), cell)
        for cell in group:
            answer = by_id.get(cell["cell_id"])
            if answer is None:
                print(f"    [{label}] {cell['key']}: не вернулась")
                continue
            for p in answer.get("posts") or []:
                p.setdefault("tone", "—")
            sc = M.score_cell(answer, cell["posts"])
            sc["key"] = cell["key"]
            scores.append(sc)
            print(f"    [{label}] {cell['key']}: постов {sc['n_posts']} тем {sc['n_themes']} "
                  f"(пустых {sc['n_generic']}) core {sc['core']} related {sc['related']} "
                  f"без темы {sc['zero']} брак-сводки {len(sc['summary_flags'])}")
        if i < len(groups):
            time.sleep(PAUSE)
    return scores


def report(name, scores):
    if not scores:
        return
    agg = M.aggregate(scores)
    joined = sum(1 for s in scores for n in s["names"] if " и " in f" {n} ")
    print(f"\n{name}: тем {agg['themes_total']} (медиана {agg['themes_median']}), "
          f"пустых {sum(s['n_generic'] for s in scores)} ({agg['generic_pct']}%), "
          f"с «и» {joined}, related {agg['related_pct']}%, "
          f"без темы {agg['zero_pct']}%, брак сводок {agg['summary_bad']}")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--stand", choices=["gold", "real", "both"], default="both")
    ap.add_argument("--repeats", type=int, default=2)
    args = ap.parse_args()
    prompt = (PROD / "_archive" / "prompt_new6_notone.txt").read_text(encoding="utf-8")
    print(f"промпт без тона: {len(prompt)} знаков (полный new6: 17215)\n")

    if args.stand in ("gold", "both"):
        cells = load_gold()
        print("[gold, соло]")
        report("gold соло", measure(cells, prompt, "gold-соло"))
        time.sleep(PAUSE)
        print("\n[gold, батч]")
        report("gold батч", measure(cells, prompt, "gold-батч", batch=True))
        time.sleep(PAUSE)

    if args.stand in ("real", "both"):
        cells = load_real()
        for rep in range(args.repeats):
            print(f"\n[real, повтор {rep + 1}]")
            report(f"real #{rep + 1}", measure(cells, prompt, f"real#{rep + 1}"))
            time.sleep(PAUSE)

    print("\nдля сравнения, ПОЛНЫЙ new6 (с тоном):")
    print("  gold соло: тем 34 (медиана 5), пустых 2, с «и» ?, related 12.9%, без темы 32.0%, брак 0")
    print("  gold батч: тем 23 (медиана 3), related 60.0%, без темы 41.7%, брак 1")
    print("  real:      тем/яч 6, пустых 4, с «и» 15-16, related 46.5-66%, без темы 57.6-58.4%")


if __name__ == "__main__":
    main()
