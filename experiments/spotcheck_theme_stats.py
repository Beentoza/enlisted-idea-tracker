"""Метрики привязки пост->тема по одному автору (только чтение)."""
from collections import Counter
from sqlalchemy import text
from database.factory import engine

AUTHOR = 81

with engine.connect() as c:
    cells = c.execute(text("""
        SELECT id, year_month, post_count, status, themes
        FROM author_month WHERE author_id = :a AND status IS TRUE
        ORDER BY year_month"""), {"a": AUTHOR}).all()
    posts = c.execute(text("""
        SELECT forum_post_id, created_at, tag, theme, fit, left(text_clean, 120) AS txt
        FROM post_tag WHERE author_id = :a AND tag IS NOT NULL
        ORDER BY created_at"""), {"a": AUTHOR}).all()

by_month_theme = {}
for cell in cells:
    by_month_theme[cell.year_month.strftime("%Y-%m")] = {t["id"]: t["name"] for t in (cell.themes or [])}

tagged = len(posts)
zero = sum(1 for p in posts if not p.theme)
fits = Counter(p.fit for p in posts)
themes_per_cell = [len(v) for v in by_month_theme.values()]

print(f"ячеек готово: {len(cells)}, постов с тегом: {tagged}")
print(f"тем на ячейку: min={min(themes_per_cell)} медиана={sorted(themes_per_cell)[len(themes_per_cell)//2]} max={max(themes_per_cell)}")
print(f"theme=0: {zero} ({zero/tagged*100:.1f}%)   привязано: {tagged-zero} ({(tagged-zero)/tagged*100:.1f}%)")
print("fit:", dict(fits))

# магнит-тема: доля крупнейшей темы среди привязанных постов ячейки
print("\n--- по месяцам (привязано / всего, крупнейшая тема) ---")
shares = []
for month, names in sorted(by_month_theme.items()):
    mp = [p for p in posts if p.created_at.strftime("%Y-%m") == month]
    att = [p for p in mp if p.theme]
    if not mp:
        continue
    dist = Counter(p.theme for p in att)
    top_id, top_n = dist.most_common(1)[0] if dist else (None, 0)
    share = top_n / len(att) if att else 0
    shares.append(share)
    print(f"{month}: постов {len(mp):4d}, тем {len(names)}, привязано {len(att):4d} "
          f"({len(att)/len(mp)*100:5.1f}%), крупнейшая {share*100:5.1f}% — {names.get(top_id, '—')}")

if shares:
    print(f"\nмедиана доли крупнейшей темы: {sorted(shares)[len(shares)//2]*100:.1f}%")

print("\n--- 12 случайных привязок fit=core (для глаз) ---")
import random
core = [p for p in posts if p.fit == "core"]
random.seed(7)
for p in random.sample(core, min(12, len(core))):
    month = p.created_at.strftime("%Y-%m")
    name = by_month_theme.get(month, {}).get(p.theme, "?")
    print(f"[{month}] «{name}» <- {p.txt!r}")
