# -*- coding: utf-8 -*-
"""
ТЕСТОВЫЙ прогон механики на случайной выборке (не ядро, выкидываемо).
Тянет N случайных постов, скорит через score_post, пишет отчёт в utf-8 файл:
распределение (доля нулей, перцентили ненулевых) + топ и середина глазами.
"""
import sys, io, re
from collections import Counter

import psycopg

# запуск из подпапки tests/: добавляем корень проекта в sys.path
import os
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from hostility_lexicon import score_post

DSN = "host=localhost port=5432 dbname=forum_statistic user=postgres password=postgres"
N = 8000
OUT = r"C:\Users\melki\AppData\Local\Temp\claude\F--Useful-AI-Docs\d0b19658-a6e8-4cff-a88b-ca6ae29ac9d9\scratchpad\hostility_report.txt"

def pct(sorted_vals, q):
    if not sorted_vals:
        return 0
    i = min(len(sorted_vals) - 1, int(q * len(sorted_vals)))
    return sorted_vals[i]

def snippet(t, n=220):
    t = re.sub(r"\s+", " ", t or "").strip()
    return t[:n] + ("…" if len(t) > n else "")

def main():
    with psycopg.connect(DSN) as conn, conn.cursor() as cur:
        cur.execute("""
            SELECT id, author_user_id, text_clean
            FROM posts
            WHERE text_clean IS NOT NULL AND length(text_clean) > 0
              AND deleted_at IS NULL AND hidden IS NOT TRUE
            ORDER BY random()
            LIMIT %s
        """, (N,))
        rows = cur.fetchall()

    scored = []
    for post_id, author, text in rows:
        r = score_post(text)
        scored.append((r["srach"], r, post_id, author, text))

    total = len(scored)
    srach_vals = [s for s, *_ in scored]
    zeros = sum(1 for s in srach_vals if s == 0)
    nonzero = sorted(s for s in srach_vals if s > 0)

    dist = Counter(srach_vals)
    mock_nonzero = sum(1 for _, r, *_ in scored if r["mock_dev"] > 0)

    buf = io.StringIO()
    w = buf.write

    w(f"=== ВЫБОРКА {total} случайных постов ===\n\n")
    w(f"Нулевой срач-балл : {zeros} ({zeros/total*100:.1f}%)\n")
    w(f"Ненулевой         : {total-zeros} ({(total-zeros)/total*100:.1f}%)\n")
    w(f"mock_dev>0        : {mock_nonzero} ({mock_nonzero/total*100:.1f}%)\n\n")

    w("Гистограмма балла (0..10+):\n")
    for k in range(0, 11):
        c = dist.get(k, 0)
        w(f"  {k:>2}: {c:>5}  {'#'*min(60, c*60//max(1,dist[0] or 1))}\n")
    hi = sum(v for k, v in dist.items() if k > 10)
    w(f"  >10: {hi:>5}\n\n")

    if nonzero:
        w("Перцентили НЕНУЛЕВЫХ баллов:\n")
        for q in (0.25, 0.5, 0.75, 0.90, 0.95, 0.99):
            w(f"  p{int(q*100):>2}: {pct(nonzero, q)}\n")
        w(f"  max: {nonzero[-1]}\n\n")

    scored.sort(key=lambda x: x[0], reverse=True)

    w("=== ТОП-25 по срач-баллу ===\n")
    for s, r, pid, author, text in scored[:25]:
        w(f"\n[{s}] ch={r['challenge']} co={r['condescend']} di={r['dismiss']} "
          f"bang={r['bang']} youq={r['you_q']}(raw={int(r['you_q_raw'])}) "
          f"mock={r['mock_dev']}  pid={pid} author={author}\n")
        w(f"    {snippet(text)}\n")

    # середина: посты с баллом около медианы ненулевых
    med = pct(nonzero, 0.5) if nonzero else 0
    mid = [x for x in scored if x[0] == med][:12]
    w(f"\n=== СЕРЕДИНА (балл = {med}, медиана ненулевых), 12 шт ===\n")
    for s, r, pid, author, text in mid:
        w(f"\n[{s}] ch={r['challenge']} co={r['condescend']} di={r['dismiss']} "
          f"bang={r['bang']} youq={r['you_q']} mock={r['mock_dev']}  pid={pid}\n")
        w(f"    {snippet(text)}\n")

    with open(OUT, "w", encoding="utf-8") as f:
        f.write(buf.getvalue())
    print(f"OK: {total} scored, report -> {OUT}")

if __name__ == "__main__":
    main()
