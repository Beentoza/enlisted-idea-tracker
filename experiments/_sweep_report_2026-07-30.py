"""Свод свипа K из сырья prompt_ab_full: медиана тем, SD по повторам, полоса, потери.

Читает json, ничего не запрашивает. Числа по ячейкам печатаются целиком — агрегат
без них в этом проекте не принимается: шум поячеечный, одна перевернувшаяся ячейка
двигает свод на 10-20 пунктов.

Рука, не вернувшая ни одной ячейки (429, обрыв), даёт пустой agg — она считается
провалом рунга, а не пропускается молча.
"""
import json
import re
import statistics as st
import sys
from collections import defaultdict
from pathlib import Path

path = Path(sys.argv[1])
data = json.loads(path.read_text(encoding="utf-8"))

runs = defaultdict(dict)                      # K -> номер повтора -> метка
for label in data:
    m = re.match(r".*_K(\d+)(?:#(\d+))?$", label)
    if m:
        runs[int(m.group(1))][int(m.group(2) or 1)] = label

print(f"файл: {path}   рук: {len(data)}   рунгов: {sorted(runs)}")

per_cell, per_lost = defaultdict(dict), defaultdict(dict)
keys = []
for k in sorted(runs):
    for r in sorted(runs[k]):
        for c in data[runs[k][r]]["cells"]:
            per_cell[c["key"]][(k, r)] = c["n_themes"]
            per_lost[c["key"]][(k, r)] = c["n_posts"] - c["n_returned"]
            if c["key"] not in keys:
                keys.append(c["key"])

print("\n== по ячейкам: число тем (— = ячейка не вернулась) ==")
cols = [(k, r) for k in sorted(runs) for r in sorted(runs[k])]
print("ячейка".ljust(20) + "".join(f"K{k}#{r}".rjust(8) for k, r in cols))
for key in keys:
    print(key.ljust(20) + "".join(str(per_cell[key].get(c, "—")).rjust(8) for c in cols))

print("\n== свод по рунгам ==")
print(f"{'K':>3}{'рук':>5}{'медиана тем':>14}{'SD по повторам':>16}{'в полосе %':>12}"
      f"{'вернулось ячеек':>17}{'потеряно постов':>17}{'тем всего':>11}")
for k in sorted(runs):
    labels = [runs[k][r] for r in sorted(runs[k])]
    # aggregate() на нуле ячеек возвращает {}, но main дописывает туда метрики тона —
    # поэтому пустую руку узнаём по отсутствию тематических ключей, а не по len(agg)
    dead = [lb for lb in labels if "themes_median" not in data[lb]["agg"]]
    meds, bands, back, lost, totals = [], [], [], [], []
    for lb in labels:
        agg, cells = data[lb]["agg"], data[lb]["cells"]
        if "themes_median" not in agg:
            back.append(0)
            continue
        meds.append(agg["themes_median"])
        bands.append(agg["band_ok_pct"])
        back.append(agg["cells"])
        lost.append(sum(c["n_posts"] - c["n_returned"] for c in cells))
        totals.append(agg["themes_total"])
    # SD считаем по ПОЯЧЕЕЧНЫМ числам: медиана по 8 ячейкам тупая, три её значения
    # почти всегда совпадут и SD выйдет нулевой независимо от реального разброса
    sds = []
    for key in keys:
        vals = [per_cell[key][(k, r)] for r in sorted(runs[k]) if (k, r) in per_cell[key]]
        if len(vals) > 1:
            sds.append(st.stdev(vals))
    sd = st.mean(sds) if sds else float("nan")
    if not meds:
        print(f"{k:>3}{len(labels):>5}{'—':>14}{'—':>16}{'—':>12}{0:>17}{'—':>17}{'—':>11}"
              f"   ВСЕ РУКИ ПУСТЫ: {', '.join(dead)}")
        continue
    note = f"   пусты: {', '.join(dead)}" if dead else ""
    print(f"{k:>3}{len(labels):>5}{st.median(meds):>14.1f}{sd:>16.2f}{st.mean(bands):>12.1f}"
          f"{st.mean(back):>17.1f}{sum(lost):>17}{st.mean(totals):>11.1f}{note}")

print("\nSD — средняя по ячейкам выборочная SD числа тем на повторах рунга.")

lost_any = [(key, c, v) for key in keys for c, v in per_lost[key].items() if v]
if lost_any:
    print("\n== где терялись посты ==")
    for key, (k, r) in sorted({(key, c) for key, c, _ in lost_any}):
        print(f"  K{k}#{r} {key}: потеряно {per_lost[key][(k, r)]}")
else:
    print("\nпотерь постов нет ни в одной руке")
