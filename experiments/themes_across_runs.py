"""Метрики тем по ВСЕМ сохранённым прогонам автора — из tsv, без обращения к API.

Считаем то, что видно в выгрузке: доля постов без темы, сколько РАЗНЫХ тем реально
получило хотя бы один пост в месяце, доля крупнейшей темы, доля generic-названий.
"""
import csv
import re
import statistics as st
from collections import Counter, defaultdict
from pathlib import Path

HERE = Path("F:/Programming/Project/Forum Statistic/experiments")
RUNS = [
    ("прогон 1 — темы, первая версия",      "tags__TheLucky_themes_v1.tsv"),
    ("прогон 2 — правка тем",               "tags__TheLucky_themes_v2.tsv"),
    ("прогон 3 — перестановка + ужатие",    "tags__TheLucky_themes_v3.tsv"),
    ("прогон 4 — v4 (полные примеры)",      "tags__TheLucky_themes_v4.tsv"),
    ("прогон 5 — v4 ПОВТОР (тот же промпт)", "tags__TheLucky.tsv"),
]
GENERIC = re.compile(r"баланс|механик|ошибк|баг[^-]|проблем|улучшен|оружи|игры", re.I)


def metrics(path):
    posts, themes_of_month = [], defaultdict(set)
    with open(path, encoding="utf-8", newline="") as f:
        for row in csv.DictReader(f, delimiter="\t"):
            if not row["tag"]:
                continue
            theme = int(row["theme"]) if row["theme"] else 0
            posts.append((row["month"], theme))
            if theme and row["theme_name"]:
                themes_of_month[row["month"]].add(row["theme_name"])

    zero = sum(1 for _, t in posts if not t)
    per_month = defaultdict(list)
    for month, theme in posts:
        per_month[month].append(theme)

    magnets, used = [], []
    for month, ts in per_month.items():
        att = [t for t in ts if t]
        if att:
            magnets.append(Counter(att).most_common(1)[0][1] / len(att))
        used.append(len(themes_of_month[month]))

    names = [n for s in themes_of_month.values() for n in s]
    generic = sum(1 for n in names if GENERIC.search(n))
    return {
        "постов": len(posts),
        "без темы %": round(zero / len(posts) * 100, 1),
        "тем с постами (медиана)": st.median(used),
        "магнит (медиана) %": round(st.median(magnets) * 100, 1) if magnets else None,
        "generic %": round(generic / len(names) * 100) if names else None,
    }


rows = [(label, metrics(HERE / f)) for label, f in RUNS]
keys = list(rows[0][1])
w = max(len(l) for l, _ in rows)
print(" " * w + "  " + "  ".join(f"{k:>24s}" for k in keys))
for label, m in rows:
    print(f"{label:<{w}}  " + "  ".join(f"{str(m[k]):>24s}" for k in keys))

print("\nразброс между прогонами (min..max):")
for k in keys[1:]:
    vals = [m[k] for _, m in rows if m[k] is not None]
    print(f"  {k}: {min(vals)} .. {max(vals)}")
