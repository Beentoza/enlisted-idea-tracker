"""Свип планки числа тем: правда ли, что требование «7 тем» само плодит склейки.

ГИПОТЕЗА. Пустые имена вида «баланс X и Y» — не стилистическая небрежность, а
ДОБИВКА до числа: когда промпт требует 7 тем, а честных якорей в месяце 5, модель
склеивает два предмета в одно имя, чтобы добрать счёт. Если так, то снижение планки
должно убирать пустые имена, и тогда «больше тем» и «честные имена» — это размен,
а не два независимых требования.

Стенд: РЕАЛЬНЫЕ ячейки 101-150 постов у РАЗНЫХ авторов (не нарезка одного месяца).
Берутся детерминированно по id, в БД ничего не пишется. Каждая версия гоняется
соло по REPEATS раз, потому что на крупных ячейках прогон не детерминирован и
одиночное сравнение ничего не значит.

    .venv\\Scripts\\python.exe -m experiments.theme_target_sweep new3 new4 new5
"""
import json
import statistics
import sys
import time
from collections import Counter
from pathlib import Path

import httpx
from google.genai import errors, types
from sqlalchemy import text

from database.factory import engine
from LLM_posts.LLM_requests import BatchSummary, client, serialize
from experiments import prompt_metrics as M

sys.stdout.reconfigure(encoding="utf-8")

HERE = Path(__file__).resolve().parent
PROD = HERE.parent / "LLM_posts"
MODEL = "models/gemini-3.1-flash-lite"
N_CELLS = 6
REPEATS = 2
PAUSE = 13

pick_sql = text("""
    SELECT DISTINCT ON (am.author_id) am.id, am.author_id, u.username,
           am.year_month, am.post_count
    FROM author_month am JOIN users u ON u.id = am.author_id
    WHERE am.post_count BETWEEN :lo AND :hi
    ORDER BY am.author_id, am.id
""")
posts_sql = text("""
    SELECT forum_post_id, text_clean FROM post_tag
    WHERE author_id = :a AND created_at >= :m AND created_at < :m + interval '1 month'
    ORDER BY created_at
""")


def load_cells(lo=101, hi=150, n=N_CELLS):
    cells = []
    with engine.connect() as conn:
        rows = conn.execute(pick_sql, {"lo": lo, "hi": hi}).all()
        for row in rows[:n]:
            posts = conn.execute(posts_sql, {"a": row.author_id, "m": row.year_month}).all()
            if not posts:
                continue
            cells.append({"cell_id": len(cells) + 1,
                          "key": f"{row.username} {row.year_month:%Y-%m}",
                          "posts": [{"post_id": p, "text": t or ""} for p, t in posts]})
    return cells


def ask(cell, prompt):
    config = types.GenerateContentConfig(
        system_instruction=prompt, temperature=0,
        response_mime_type="application/json", response_schema=BatchSummary,
        thinking_config=types.ThinkingConfig(thinking_budget=0))
    payload = [{"cell_id": cell["cell_id"], "posts": cell["posts"]}]
    for _ in range(5):
        try:
            resp = client.models.generate_content(
                model=MODEL, contents=serialize(payload), config=config)
        except (httpx.HTTPError, errors.APIError) as error:
            print(f"      {type(error).__name__} -> sleep 30")
            time.sleep(30)
            continue
        try:
            return json.loads(resp.text)["cells"][0]
        except (json.JSONDecodeError, KeyError, IndexError, TypeError):
            time.sleep(10)
            continue
    return None


def joined(name):
    return " и " in f" {name} "


def main():
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    opts = dict(a[2:].split("=", 1) for a in sys.argv[1:] if a.startswith("--") and "=" in a)
    lo, hi = int(opts.get("lo", 101)), int(opts.get("hi", 150))
    n_cells = int(opts.get("cells", N_CELLS))
    global REPEATS
    REPEATS = int(opts.get("repeats", REPEATS))

    versions = [v for v in args if (PROD / f"prompt_{v}.txt").exists() or v == "cur"] or ["new3"]
    cells = load_cells(lo, hi, n_cells)
    print(f"стенд: {len(cells)} реальных ячеек {lo}-{hi} постов, "
          f"{sum(len(c['posts']) for c in cells)} постов, повторов {REPEATS}")
    for c in cells:
        print(f"   {c['key']}: {len(c['posts'])}")

    table = {}
    for version in versions:
        path = PROD / ("prompt.txt" if version == "cur" else f"prompt_{version}.txt")
        prompt = path.read_text(encoding="utf-8")
        runs = []
        for rep in range(REPEATS):
            scores = []
            print(f"\n[{version}] повтор {rep + 1}/{REPEATS}")
            for cell in cells:
                got = ask(cell, prompt)
                if not got:
                    print(f"   {cell['key']}: ответа нет")
                    continue
                sc = M.score_cell(got, cell["posts"])
                sc["key"] = cell["key"]
                scores.append(sc)
                names = sc["names"]
                print(f"   {cell['key']}: тем {sc['n_themes']} "
                      f"(пустых {sc['n_generic']}, с 'и' {sum(1 for n in names if joined(n))}) "
                      f"related {sc['related']} без темы {sc['zero']} "
                      f"neutral {sc['neutral_rate']:.0%}")
                time.sleep(PAUSE)
            if scores:
                runs.append(scores)
        table[version] = runs

    print("\n" + "=" * 92)
    print(f"{'версия':<8}{'тем/яч':>9}{'пустых':>9}{'с и':>7}{'пустых%':>10}"
          f"{'related%':>11}{'без темы%':>12}{'neutral%':>11}")
    for version, runs in table.items():
        if not runs:
            continue
        med, gen, ji, genp, rel, zero, neu = [], [], [], [], [], [], []
        for scores in runs:
            agg = M.aggregate(scores)
            med.append(statistics.median(s["n_themes"] for s in scores))
            gen.append(sum(s["n_generic"] for s in scores))
            ji.append(sum(1 for s in scores for n in s["names"] if joined(n)))
            genp.append(agg["generic_pct"])
            rel.append(agg["related_pct"])
            zero.append(agg["zero_pct"])
            neu.append(agg["neutral_pct"])

        def rng(v):
            return f"{min(v):g}" if min(v) == max(v) else f"{min(v):g}-{max(v):g}"

        print(f"{version:<8}{rng(med):>9}{rng(gen):>9}{rng(ji):>7}{rng(genp):>10}"
              f"{rng(rel):>11}{rng(zero):>12}{rng(neu):>11}")

    print("\nвсе имена по прогонам (* = пустое):")
    for version, runs in table.items():
        print(f"\n--- {version}")
        for i, scores in enumerate(runs, 1):
            for s in scores:
                for n in s["names"]:
                    mark = "*" if M.is_generic_name(n) else " "
                    print(f"  {i} {mark} {n}")

    (HERE / "theme_target_sweep.json").write_text(
        json.dumps(table, ensure_ascii=False, indent=2), encoding="utf-8")


if __name__ == "__main__":
    main()
