"""Сводит вместе сохранённые прогоны prompt_ab_full и печатает одну таблицу.

Каждый прогон складывается в свой JSON (иначе следующий затирает предыдущий),
здесь они собираются обратно. Абсолютные числа рядом с процентами намеренно:
доля пустых имён падает сама собой, когда тем становится больше, и без штук
это читается как улучшение, которого нет.

    .venv\\Scripts\\python.exe -m experiments.prompt_ab_compare
"""
import json
import sys
from pathlib import Path

sys.stdout.reconfigure(encoding="utf-8")

HERE = Path(__file__).resolve().parent
FILES = [
    ("cur",  "prompt_ab_baseline_cur.json"),
    ("new1", "prompt_ab_new1.json"),
    ("new2", "prompt_ab_new2.json"),
    ("new3", "prompt_ab_full.json"),
]

runs = {}
for label, fname in FILES:
    path = HERE / fname
    if not path.exists():
        continue
    for key, block in json.loads(path.read_text(encoding="utf-8")).items():
        stand = "gold" if key.endswith("gold") else "big"
        runs[(label, stand)] = block

labels = [l for l, _ in FILES if any(k[0] == l for k in runs)]


def cell(label, stand, fn, default="—"):
    block = runs.get((label, stand))
    if not block or not block.get("agg"):
        return default
    try:
        return fn(block["agg"], block["cells"])
    except (KeyError, TypeError, ZeroDivisionError):
        return default


ROWS = [
    ("ТЕМЫ", None),
    ("тем всего",            lambda a, c: a["themes_total"]),
    ("медиана тем",          lambda a, c: a["themes_median"]),
    ("пустых имён, шт",      lambda a, c: sum(x["n_generic"] for x in c)),
    ("пустых имён, %",       lambda a, c: a["generic_pct"]),
    ("имён с 'и', шт",       lambda a, c: sum(1 for x in c for n in x["names"] if " и " in f" {n} ")),
    ("ПРИВЯЗКА", None),
    ("core, шт",             lambda a, c: sum(x["core"] for x in c)),
    ("related, шт",          lambda a, c: sum(x["related"] for x in c)),
    ("related, %",           lambda a, c: a["related_pct"]),
    ("без темы, %",          lambda a, c: a["zero_pct"]),
    ("разброс без темы, пп", lambda a, c: round(a["zero_spread"][1] - a["zero_spread"][0], 1)),
    ("ТОН", None),
    ("строго, %",            lambda a, c: a.get("строго%", "—")),
    ("мягко, %",             lambda a, c: a.get("мягко%", "—")),
    ("недобор резких",       lambda a, c: a.get("недобор", "—")),
    ("ложных резких",        lambda a, c: a.get("ложных", "—")),
    ("neutral, %",           lambda a, c: a["neutral_pct"]),
    ("ячеек всё-neutral",    lambda a, c: a["all_neutral_cells"]),
    ("SUMMARY", None),
    ("с браком, шт",         lambda a, c: a["summary_bad"]),
]

for stand, title in (("gold", "СТЕНД GOLD — 8 ячеек / 103 поста, есть ручной тон"),
                     ("big", "СТЕНД BIG — 4 ячейки по 108 постов")):
    if not any(k[1] == stand for k in runs):
        continue
    print("\n" + "=" * 72)
    print(title)
    print("=" * 72)
    print(f"{'метрика':<24}" + "".join(f"{l:>11}" for l in labels))
    for name, fn in ROWS:
        if fn is None:
            print(f"-- {name}")
            continue
        print(f"{name:<24}" + "".join(f"{str(cell(l, stand, fn)):>11}" for l in labels))

print("\nПояснения:")
print("  пустых имён — имя, где нет ни одного конкретного слова, либо половина")
print("                склейки через 'и' целиком из общих слов;")
print("  недобор     — gold резкий, модель дала neutral; это ось «Резкость»;")
print("  разброс     — макс минус мин доли постов без темы по ячейкам прогона.")
