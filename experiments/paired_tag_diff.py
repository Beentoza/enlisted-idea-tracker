"""Парное сравнение двух прогонов одного автора ПО ОДНИМ И ТЕМ ЖЕ постам."""
import csv
from collections import Counter
from pathlib import Path

HERE = Path("F:/Programming/Project/Forum Statistic/experiments")
HARSH = {"challenge", "condescend", "dismiss"}
WARM = {"friendly", "deescalate"}


def load(path):
    tags = {}
    with open(path, encoding="utf-8", newline="") as f:
        for row in csv.DictReader(f, delimiter="\t"):
            if row["tag"]:
                tags[int(row["post_id"])] = row["tag"]
    return tags


v1 = load(HERE / "tags__TheLucky_themes_v1.tsv")   # промпт до правки тем
v2 = load(HERE / "tags__TheLucky.tsv")             # после правки
both = v1.keys() & v2.keys()
print(f"постов с тегом: v1={len(v1)}, v2={len(v2)}, в ОБОИХ прогонах={len(both)}")

same = sum(1 for p in both if v1[p] == v2[p])
print(f"тег совпал: {same} ({same/len(both)*100:.1f}%)")

print("\nраспределение на общих постах:")
c1, c2 = Counter(v1[p] for p in both), Counter(v2[p] for p in both)
for tag in sorted(set(c1) | set(c2), key=lambda t: -c1.get(t, 0)):
    print(f"  {tag:11s} v1={c1.get(tag,0):5d}  v2={c2.get(tag,0):5d}  {c2.get(tag,0)-c1.get(tag,0):+d}")

h1 = sum(1 for p in both if v1[p] in HARSH)
h2 = sum(1 for p in both if v2[p] in HARSH)
w1 = sum(1 for p in both if v1[p] in WARM)
w2 = sum(1 for p in both if v2[p] in WARM)
print(f"\nрезких:  v1={h1} -> v2={h2} ({(h2-h1)/max(h1,1)*100:+.0f}%)")
print(f"тёплых:  v1={w1} -> v2={w2} ({(w2-w1)/max(w1,1)*100:+.0f}%)")

print("\nкуда ушли расхождения (v1 -> v2), топ-10:")
moves = Counter((v1[p], v2[p]) for p in both if v1[p] != v2[p])
for (a, b), n in moves.most_common(10):
    print(f"  {a:11s} -> {b:11s} {n}")
