"""Тестовый прогон текущего промпта на 18 ячейках РАЗНЫХ авторов (5..150 постов).

Ничего не пишет в БД и не застолбляет ячейки: только читает посты, зовёт модель и
печатает результат для глазной проверки. Батчи режутся по числу постов, чтобы
выход укладывался в бюджет.
"""
import random
from collections import Counter

from sqlalchemy import text

from database.factory import engine
from LLM_posts import LLM_requests

MODEL = "models/gemini-3.1-flash-lite"
BANDS = [(5, 20, 6), (21, 50, 5), (51, 100, 4), (101, 150, 3)]
POSTS_PER_REQUEST = 350          # ~350*30 = 10.5k выхода, с запасом до 18k
SEED = 11

pick_sql = text("""
    SELECT DISTINCT ON (am.author_id) am.id, am.author_id, u.username, am.year_month, am.post_count
    FROM author_month am JOIN users u ON u.id = am.author_id
    WHERE am.post_count BETWEEN :lo AND :hi AND am.author_id <> 81
    ORDER BY am.author_id, random()
""")
posts_sql = text("""
    SELECT forum_post_id, text_clean FROM post_tag
    WHERE author_id = :a AND created_at >= :m AND created_at < :m + interval '1 month'
    ORDER BY created_at
""")

rng = random.Random(SEED)
picked, seen_authors = [], set()
with engine.connect() as c:
    for lo, hi, n in BANDS:
        rows = [r for r in c.execute(pick_sql, {"lo": lo, "hi": hi}) if r.author_id not in seen_authors]
        rng.shuffle(rows)
        for r in rows[:n]:
            seen_authors.add(r.author_id)
            picked.append(r)
    cells, meta = [], {}
    for r in picked:
        rows = c.execute(posts_sql, {"a": r.author_id, "m": r.year_month}).all()
        cells.append({"cell_id": r.id, "posts": [{"post_id": p, "text": t} for p, t in rows]})
        meta[r.id] = (r.username, r.year_month.strftime("%Y-%m"), r.post_count)

print(f"взято {len(cells)} ячеек, авторов {len(seen_authors)}, постов {sum(len(c['posts']) for c in cells)}\n")

batches, cur, cur_n = [], [], 0
for cell in sorted(cells, key=lambda c: len(c["posts"])):
    if cur and cur_n + len(cell["posts"]) > POSTS_PER_REQUEST:
        batches.append(cur)
        cur, cur_n = [], 0
    cur.append(cell)
    cur_n += len(cell["posts"])
if cur:
    batches.append(cur)

results = []
for i, batch in enumerate(batches, 1):
    n = sum(len(c["posts"]) for c in batch)
    print(f"[запрос {i}/{len(batches)}] ячеек {len(batch)}, постов {n}", flush=True)
    parsed = LLM_requests.format_answer(
        LLM_requests.compress(LLM_requests.serialize(batch), llm_model=MODEL))
    ok, bad, partial = LLM_requests.partition_cells(batch, parsed)
    print(f"   ok={len(ok)} partial={len(partial)} bad={len(bad)}", flush=True)
    results += ok + partial

print("\n" + "=" * 100)
for got in sorted(results, key=lambda g: meta[g["cell_id"]][2]):
    user, month, pc = meta[got["cell_id"]]
    posts = got["posts"]
    names = {t["id"]: t["name"] for t in (got.get("themes") or [])}
    zero = sum(1 for p in posts if not p["theme"])
    tones = Counter(p["tone"] for p in posts)
    print(f"\n### {user} {month} — {pc} постов, тем {len(names)}")
    for tid, nm in sorted(names.items()):
        core = sum(1 for p in posts if p["theme"] == tid and p["fit"] == "core")
        rel = sum(1 for p in posts if p["theme"] == tid and p["fit"] == "related")
        print(f"   {tid}. {nm} — core {core}, related {rel}")
    print(f"   без темы: {zero}/{len(posts)} ({zero/max(len(posts),1)*100:.0f}%)")
    print(f"   тон: {', '.join(f'{t}={n}' for t, n in tones.most_common())}")
    print(f"   сводка: {(got.get('summary') or '')[:220]}")
    for p in [p for p in posts if p["fit"] == "core"][:2]:
        src = next((x["text"] for c in cells if c["cell_id"] == got["cell_id"]
                    for x in c["posts"] if x["post_id"] == p["post_id"]), "")
        print(f"   core «{names.get(p['theme'], '?')}» <- {' '.join((src or '').split())[:110]!r}")

allp = [p for g in results for p in g["posts"]]
allnames = [t["name"] for g in results for t in (g.get("themes") or [])]
zero = sum(1 for p in allp if not p["theme"])
print("\n" + "=" * 100)
print(f"ИТОГО: постов {len(allp)}, без темы {zero/len(allp)*100:.1f}%, "
      f"тем {len(allnames)} (медиана на ячейку {sorted(len(g.get('themes') or []) for g in results)[len(results)//2]})")
print("тон:", dict(Counter(p["tone"] for p in allp).most_common()))
print("все темы:", allnames)
