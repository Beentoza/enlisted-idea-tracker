"""A/B промптов на голдсете: v1 (prompt.py.bak) против v2 (текущий prompt.py).

Зачем: правку промпта нельзя оценивать по одному месяцу одного автора — там всё
тонет в разбросе. Здесь 103 поста с РУЧНОЙ разметкой (goldset_manual.tsv) и оба
промпта гоняются по одному и тому же сырью.

Каждый промпт гоняется в ДВУХ режимах, потому что подозрение как раз на состав
запроса, а не на текст промпта:
    solo  — 8 запросов, по одной ячейке в каждом;
    batch — 1 запрос, все 8 ячеек разом.

Метрики (gold умеет альтернативы через "|", напр. "neutral|challenge"):
    строго  — тег совпал с ПЕРВОЙ меткой;
    мягко   — тег попал в любую из допустимых;
    недобор — ПЕРВАЯ метка резкая (challenge/condescend/dismiss), модель дала neutral;
    спорных — первая метка neutral, резкий тег стоит альтернативой, модель дала
              neutral: разметчик и промпт тут требуют разного, это не промах модели;
    ложная  — gold neutral, модель дала резкий.
Недобор — это ровно то, что убивает ось «Резкость».

Запуск из корня проекта:  python -m experiments.goldset_prompt_ab
"""
import csv
import json
import sys
import time
from collections import Counter, defaultdict
from pathlib import Path

import httpx
from google.genai import errors, types

from LLM_posts.LLM_requests import BatchSummary, client, serialize

sys.stdout.reconfigure(encoding="utf-8")

HERE = Path(__file__).resolve().parent
PROD = HERE.parent / "LLM_posts"        # боевой промпт живёт в пакете, не в стенде
GOLD = HERE / "goldset_manual.tsv"
PROMPTS = {
    "v1": HERE / "prompt.py.bak",       # исходный
    "v2": HERE / "prompt_v2.py.bak",    # + конкретика в summary, чеклист только по резким
    "v3": HERE / "prompt_v3.py.bak",    # тот же чеклист, но симметричный (тепло тоже ловим)
    "v4": HERE / "prompt_v4.py.bak",    # challenge = укол/недоверие, а не сам факт вопроса
    # ВНИМАНИЕ: v4 в бой не пошёл — боевым остался вариант без его оговорки про вопросы.
    "v5": HERE / "prompt_v5.py.bak",    # прошлый боевой: themes = список строк, без привязки постов
    "cur": PROD / "prompt.txt",         # боевой сейчас: themes {id,name} + theme/fit на пост
}

# какие версии гонять: `python -m experiments.goldset_prompt_ab v3 v4`
VERSIONS = [a for a in sys.argv[1:] if a in PROMPTS] or list(PROMPTS)
OUT_TSV = HERE / "goldset_prompt_ab.tsv"

MODEL = "models/gemini-3.1-flash-lite"
HARSH = {"challenge", "condescend", "dismiss"}
PAUSE = 5  # сек между запросами, чтобы не влететь в RPM


def load_prompt(path: Path) -> str:
    """Боевой промпт лежит обычным текстом (.txt) — читаем как есть.
    Старые версии сохранены как .bak с кодом Python: из них достаём batch_prompt
    через exec, не импортируя файл как модуль."""
    if path.suffix == ".txt":
        return path.read_text(encoding="utf-8")
    ns: dict = {}
    exec(path.read_text(encoding="utf-8"), ns)
    return ns["batch_prompt"]


def load_gold():
    """[(cell_id:int, cell_key:str, [(post_id, text)]), ...] + {post_id: [допустимые метки]}"""
    cells, gold = defaultdict(list), {}
    # utf-8-sig: у файла BOM, иначе первый столбец читается как '﻿ячейка'
    with GOLD.open(encoding="utf-8-sig", newline="") as f:
        for row in csv.DictReader(f, delimiter="\t"):
            pid = int(row["post_id"])
            cells[row["ячейка"]].append((pid, row["текст"]))
            gold[pid] = [t.strip() for t in row["gold_тон"].split("|") if t.strip()]
    ordered = []
    for i, (key, posts) in enumerate(cells.items(), 1):
        ordered.append({"cell_id": i, "key": key, "posts": [{"post_id": p, "text": t} for p, t in posts]})
    return ordered, gold


def ask(cells, prompt: str) -> dict:
    """Один запрос. Возвращает {post_id: tone}; пропавшие посты просто не попадут."""
    config = types.GenerateContentConfig(
        system_instruction=prompt,
        temperature=0,
        response_mime_type="application/json",
        response_schema=BatchSummary,
        thinking_config=types.ThinkingConfig(thinking_budget=0),
    )
    for attempt in range(6):
        try:
            resp = client.models.generate_content(model=MODEL, contents=serialize(cells), config=config)
        except httpx.HTTPError as error:
            print(f"    httpx {type(error).__name__} -> sleep 20 ({error})")
            time.sleep(20)
            continue
        except errors.APIError as error:
            print(f"    APIError {getattr(error, 'code', None)} -> sleep 30")
            time.sleep(30)
            continue
        out = {}
        try:
            for cell in json.loads(resp.text)["cells"]:
                for post in cell.get("posts", []):
                    out[int(post["post_id"])] = post["tone"]
        except (json.JSONDecodeError, KeyError, TypeError, ValueError) as error:
            print(f"    плохой JSON ({error}) -> ретрай")
            time.sleep(10)
            continue
        return out
    return {}


def run_mode(cells, prompt: str, mode: str) -> dict:
    if mode == "batch":
        return ask(cells, prompt)
    tags = {}
    for cell in cells:
        tags.update(ask([cell], prompt))
        time.sleep(PAUSE)
    return tags


def score(tags: dict, gold: dict) -> dict:
    """Недобор считается по ОСНОВНОЙ метке (alts[0]), а не по всему набору.

    Прежняя редакция смотрела на `HARSH & set(alts)`, то есть засчитывала недобор
    и там, где основная метка — neutral, а резкий тег стоит лишь допустимой
    альтернативой. Такой пост давал ОДНОВРЕМЕННО строго-правильный ответ и
    промах; ниже их числа недобор было не опустить, не сломав strict_pct, и
    именно это выглядело «разменом» в таблице выноса тона.

    Спорные посты не выброшены, а вынесены в `disputed`: gold "neutral|резкий",
    модель ответила neutral. Это места, где памятка разметчику («neutral —
    значение по умолчанию, сомневаешься — ставь его») расходится с промптом
    (prompt.txt:224: "neutral is a verdict, not a safe fallback"). Число само по
    себе — факт о разметке, а не о модели. Разбор — _diagnosis_2026-07-28.md, Г4.
    """
    strict = lenient = miss = 0
    undershoot = false_harsh = disputed = 0
    for pid, alts in gold.items():
        got = tags.get(pid)
        if got is None:
            miss += 1
            continue
        if got == alts[0]:
            strict += 1
        if got in alts:
            lenient += 1
        if got == "neutral" and alts[0] in HARSH:
            undershoot += 1
        if got == "neutral" and alts[0] == "neutral" and HARSH & set(alts[1:]):
            disputed += 1
        if got in HARSH and alts == ["neutral"]:
            false_harsh += 1
    n = len(gold)
    return {"strict": strict, "lenient": lenient, "dropped": miss,
            "strict_pct": round(strict * 100 / n, 1), "lenient_pct": round(lenient * 100 / n, 1),
            "undershoot": undershoot, "false_harsh": false_harsh, "disputed": disputed}


def main():
    cells, gold = load_gold()
    n_posts = sum(len(c["posts"]) for c in cells)
    print(f"голдсет: {len(cells)} ячеек, {n_posts} постов, размеченных {len(gold)}")

    prompts = {label: load_prompt(PROMPTS[label]) for label in VERSIONS}
    results, table = {}, {}
    for version, prompt in prompts.items():
        for mode in ("solo", "batch"):
            label = f"{version}_{mode}"
            print(f"[run] {label} ...")
            tags = run_mode(cells, prompt, mode)
            table[label] = tags
            results[label] = score(tags, gold)
            r = results[label]
            print(f"[run] {label}: строго {r['strict_pct']}% мягко {r['lenient_pct']}% "
                  f"недобор {r['undershoot']} спорных {r['disputed']} "
                  f"ложных {r['false_harsh']} потеряно {r['dropped']}")
            time.sleep(PAUSE)

    cols = list(table)
    with OUT_TSV.open("w", encoding="utf-8", newline="") as f:
        w = csv.writer(f, delimiter="\t")
        w.writerow(["ячейка", "post_id", "gold"] + cols + ["текст"])
        for cell in cells:
            for post in cell["posts"]:
                pid = post["post_id"]
                w.writerow([cell["key"], pid, "|".join(gold[pid])]
                           + [table[c].get(pid, "") for c in cols]
                           + [post["text"]])

    print("\n" + "=" * 78)
    print(f"{'прогон':<10} {'строго':>8} {'мягко':>8} {'недобор':>9} {'спорных':>8} "
          f"{'ложных':>8} {'потеряно':>9}")
    for label, r in results.items():
        print(f"{label:<10} {r['strict_pct']:>7}% {r['lenient_pct']:>7}% "
              f"{r['undershoot']:>9} {r['disputed']:>8} {r['false_harsh']:>8} {r['dropped']:>9}")
    gold_harsh = sum(1 for alts in gold.values() if HARSH & set(alts))
    gold_harsh_first = sum(1 for alts in gold.values() if alts[0] in HARSH)
    print(f"\nв голдсете резких основной меткой: {gold_harsh_first} из {len(gold)} "
          f"(с альтернативами — {gold_harsh}; разница {gold_harsh - gold_harsh_first} = спорные)")
    print(f"распределение gold: {Counter(a[0] for a in gold.values()).most_common()}")
    print(f"построчно: {OUT_TSV}")


if __name__ == "__main__":
    main()
