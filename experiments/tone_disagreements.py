"""Выгрузка расхождений по тону: где модели разошлись, с полным текстом поста.

Зачем: голдсет — это чья-то разметка, и в спорных местах она сама может быть
неправа (там и стоят альтернативы через «|»). Поэтому сравнение «кто ближе к
голдсету» не отвечает на вопрос «кто прав». Здесь выгружается сырьё для РУЧНОГО
разбора: текст поста и что поставила каждая модель.

Порядок вывода — от самых спорных (разошлись все) к менее спорным.

    .venv\\Scripts\\python.exe -m experiments.tone_disagreements
    .venv\\Scripts\\python.exe -m experiments.tone_disagreements --all   # включая согласные
"""
import csv
import json
import sys
from collections import Counter, defaultdict
from pathlib import Path

sys.stdout.reconfigure(encoding="utf-8")

HERE = Path(__file__).resolve().parent
TAGS = HERE / "tone_models_tags.json"     # {модель: {post_id: tone}}


def load_gold():
    gold, text, cell = {}, {}, {}
    with (HERE / "goldset_manual.tsv").open(encoding="utf-8-sig", newline="") as f:
        for row in csv.DictReader(f, delimiter="\t"):
            pid = int(row["post_id"])
            gold[pid] = [t.strip() for t in row["gold_тон"].split("|") if t.strip()]
            text[pid] = " ".join(row["текст"].split())
            cell[pid] = row["ячейка"]
    return gold, text, cell


def main():
    show_all = "--all" in sys.argv
    if not TAGS.exists():
        print(f"нет {TAGS} — сначала прогнать experiments.tone_models_probe")
        return
    tags = json.loads(TAGS.read_text(encoding="utf-8"))
    gold, text, cell = load_gold()
    models = list(tags)

    rows = []
    for pid in gold:
        got = {m: tags[m].get(str(pid)) or tags[m].get(pid) for m in models}
        vals = [v for v in got.values() if v]
        if not vals:
            continue
        n_distinct = len(set(vals))
        if n_distinct == 1 and not show_all:
            continue
        rows.append((n_distinct, pid, got))

    rows.sort(key=lambda r: (-r[0], r[1]))
    print(f"расхождений: {len(rows)} из {len(gold)} постов\n")
    print(f"{'post_id':<9}{'голдсет':<22}" + "".join(f"{m:<13}" for m in models) + "текст")
    print("-" * 130)
    for n, pid, got in rows:
        g = "|".join(gold[pid])
        line = f"{pid:<9}{g:<22}" + "".join(f"{(got[m] or '—'):<13}" for m in models)
        print(line + text[pid][:300])
        print()

    print("\nсводка расхождений по парам:")
    for i, a in enumerate(models):
        for b in models[i + 1:]:
            diff = sum(1 for _, pid, got in rows if got[a] and got[b] and got[a] != got[b])
            print(f"  {a} vs {b}: {diff}")

    print("\nраспределение тегов по моделям:")
    for m in models:
        c = Counter(v for v in tags[m].values() if v)
        print(f"  {m:<10} {dict(c.most_common())}")


if __name__ == "__main__":
    main()
