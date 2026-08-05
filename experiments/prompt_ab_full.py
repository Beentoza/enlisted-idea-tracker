"""A/B промптов по ВСЕМ осям сразу: тон + темы + привязка + summary.

Отличие от goldset_prompt_ab.py: тот меряет только тон (там есть ручная
разметка). Здесь к нему добавлены механические метрики тем/summary
(experiments/prompt_metrics.py) и ВТОРОЙ стенд — крупные ячейки, без которых
требование «4-8 тем при 30+ постах» не проверяется в принципе: в голдсете
самая большая ячейка — 18 постов.

Два стенда:
  gold — 8 ячеек / 103 поста из goldset_manual.tsv, есть ручной тон.
         Меряет: тон (строго/мягко/недобор/ложные) + имена тем + summary.
  big  — 4 ячейки по 108 постов, нарезанные из cell_658_2024_02.json
         (реальный месяц одного автора, 432 поста, БД не нужна).
         Меряет: число тем в полосе 30+, core/related, долю постов без темы.
         Нарезка синтетическая — это осознанная цена за то, чтобы получить
         ячейки в диапазоне 100-130 постов, на который жалуются.

Запуск из корня проекта:
    .venv\\Scripts\\python.exe -m experiments.prompt_ab_full cur new
    .venv\\Scripts\\python.exe -m experiments.prompt_ab_full cur new --stand gold
    .venv\\Scripts\\python.exe -m experiments.prompt_ab_full cur --repeat 2   # проверка стабильности
"""
import argparse
import csv
import json
import sys
import time
from collections import Counter, defaultdict
from pathlib import Path

import httpx
from google.genai import errors, types

from LLM_posts.LLM_requests import BatchSummary, client, serialize
from experiments import prompt_metrics as M

sys.stdout.reconfigure(encoding="utf-8")

HERE = Path(__file__).resolve().parent
PROD = HERE.parent / "LLM_posts"
PROMPTS = {
    "cur": PROD / "prompt.txt",          # боевой сейчас
    "new": PROD / "_archive" / "prompt_new.txt",      # кандидат, итерация 1
    "new2": PROD / "_archive" / "prompt_new2.txt",    # итерация 2: без плохих образцов, тон как в боевом
    "new3": PROD / "_archive" / "prompt_new3.txt",    # итерация 3: + запрет "и" в имени темы (правило формы)
    "new4": PROD / "_archive" / "prompt_new4.txt",    # свип планки: цель 5 тем на 100+ постов
    "new5": PROD / "_archive" / "prompt_new5.txt",    # свип планки: цель 6 тем на 100+ постов
    "new6": PROD / "_archive" / "prompt_new6.txt",    # new3 с ОДНОЙ изменённой строкой: 100+ -> 6 тем
    "new7": PROD / "_archive" / "prompt_new7.txt",    # финал: имена и счёт тем мои, привязка боевая
}
MODEL = "models/gemini-3.1-flash-lite"
MODELS = {                                   # --model: полоса задаётся снаружи
    "lite": "models/gemini-3.1-flash-lite",
    "gemma": "models/gemma-4-31b-it",
}
HARSH = {"challenge", "condescend", "dismiss"}
MIN_CHARS = 0       # --min-chars: порог префильтра коротышей, 0 = не фильтровать
PAUSE = 13          # 5 RPM у flash-lite — держим дистанцию
PAUSE_GEMMA = 20    # упор в TPM (~14.5k входа в минуту), не в RPM
BIG_CHUNK = 108     # 432 / 4 -> ячейки по 108 постов


def load_prompt(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def load_gold():
    cells, gold = defaultdict(list), {}
    with (HERE / "goldset_manual.tsv").open(encoding="utf-8-sig", newline="") as f:
        for row in csv.DictReader(f, delimiter="\t"):
            pid = int(row["post_id"])
            cells[row["ячейка"]].append((pid, row["текст"]))
            gold[pid] = [t.strip() for t in row["gold_тон"].split("|") if t.strip()]
    ordered = [{"cell_id": i, "key": key, "posts": [{"post_id": p, "text": t} for p, t in posts]}
               for i, (key, posts) in enumerate(cells.items(), 1)]
    return ordered, gold


def load_big():
    """cell_658_2024_02.json -> ячейки по BIG_CHUNK постов, в исходном порядке."""
    raw = json.loads((HERE / "cell_658_2024_02.json").read_text(encoding="utf-8"))
    posts = [{"post_id": int(p["post_id"]), "text": p["text"] or ""} for p in raw]
    cells = []
    for i in range(0, len(posts), BIG_CHUNK):
        chunk = posts[i:i + BIG_CHUNK]
        if len(chunk) < 30:            # хвост меньше полосы 30+ — не нужен
            break
        cells.append({"cell_id": len(cells) + 1, "key": f"658_2024-02_#{len(cells) + 1}",
                      "posts": chunk})
    return cells


def apply_min_chars(cells: list[dict], min_chars: int) -> list[dict]:
    """Префильтр коротышей НА СБОРКЕ PAYLOAD (фаза 2, вариант «БД не трогается»).

    Режет посты короче min_chars символов после trim. min_chars=0 — стенд ведёт
    себя ровно как прежде, ни один список не пересобирается.

    Фильтруем здесь, до score_cell, намеренно: инвариант «сколько отправлено,
    столько вернулось» в этом стенде считается по posts_sent (prompt_metrics.
    score_cell берёт n_posts из отправленного списка). Отфильтруй мы позже — и
    n_posts остался бы досоставным, а потери поехали бы на ровном месте.

    Ячейка, из которой вырезано всё, из стенда выбывает: полоса тем считается от
    числа постов (theme_band), у пустой ячейки её нет.
    """
    if min_chars <= 0:
        return cells
    out, dropped_posts, dropped_cells = [], 0, 0
    for cell in cells:
        kept = [p for p in cell["posts"] if len((p.get("text") or "").strip()) >= min_chars]
        dropped_posts += len(cell["posts"]) - len(kept)
        if not kept:
            dropped_cells += 1
            continue
        out.append({**cell, "posts": kept})
    print(f"    [min-chars {min_chars}] вырезано постов {dropped_posts}, "
          f"ячеек выбыло {dropped_cells}, осталось ячеек {len(out)}")
    return out


def ask(cells, prompt: str) -> list[dict]:
    """Один запрос. Возвращает список ячеек из ответа (или [] после ретраев).

    Гемма: только стрим (не-стрим коннект рвётся на длинной генерации) и без
    thinking_config (даёт 400) — ровно как в LLM_requests.compress.
    """
    config_kwargs = dict(
        system_instruction=prompt,
        temperature=0,
        response_mime_type="application/json",
        response_schema=BatchSummary,
    )
    if "gemma" not in MODEL:
        config_kwargs["thinking_config"] = types.ThinkingConfig(thinking_budget=0)
    config = types.GenerateContentConfig(**config_kwargs)
    for _ in range(6):
        try:
            if "gemma" in MODEL:
                parts = []
                for chunk in client.models.generate_content_stream(
                        model=MODEL, contents=serialize(cells), config=config):
                    if chunk.text:
                        parts.append(chunk.text)
                resp = type("R", (), {"text": "".join(parts)})
            else:
                resp = client.models.generate_content(model=MODEL, contents=serialize(cells), config=config)
        except httpx.HTTPError as error:
            print(f"    httpx {type(error).__name__} -> sleep 20")
            time.sleep(20)
            continue
        except errors.APIError as error:
            print(f"    APIError {getattr(error, 'code', None)} -> sleep 40")
            time.sleep(40)
            continue
        try:
            return json.loads(resp.text)["cells"]
        except (json.JSONDecodeError, KeyError, TypeError) as error:
            print(f"    плохой JSON ({error}) -> ретрай")
            time.sleep(10)
            continue
    return []


def run_batch(cells, prompt: str, label: str):
    """Батч-режим: все ячейки одним запросом — так работает бой. Считаем те же
    метрики, чтобы соло и батч сравнивались по одной линейке."""
    got = ask([{"cell_id": c["cell_id"], "posts": c["posts"]} for c in cells], prompt)
    by_id = {}
    for cell in got:
        by_id.setdefault(cell.get("cell_id"), cell)
    scores, tones = [], {}
    for cell in cells:
        answer = by_id.get(cell["cell_id"])
        if answer is None:
            print(f"    [{label}] ячейка {cell['key']}: не вернулась")
            continue
        sc = M.score_cell(answer, cell["posts"])
        sc["key"] = cell["key"]
        scores.append(sc)
        for post in answer.get("posts") or []:
            try:
                tones[int(post["post_id"])] = post.get("tone")
            except (KeyError, TypeError, ValueError):
                pass
        print(f"    [{label}] {cell['key']}: постов {sc['n_posts']} вернулось {sc['n_returned']} "
              f"тем {sc['n_themes']} core {sc['core']} related {sc['related']} "
              f"neutral {sc['neutral_rate']:.0%}")
    return scores, tones


def run_stand(cells, prompt: str, label: str):
    """Соло-режим: одна ячейка = один запрос (батч добавляет свой шум, его
    меряем отдельно). Возвращает (scores_по_ячейкам, tone_по_постам)."""
    scores, tones = [], {}
    for i, cell in enumerate(cells, 1):
        got = ask([{"cell_id": cell["cell_id"], "posts": cell["posts"]}], prompt)
        if not got:
            print(f"    [{label}] ячейка {cell['key']}: ответа нет")
            continue
        sc = M.score_cell(got[0], cell["posts"])
        sc["key"] = cell["key"]
        scores.append(sc)
        for p in got[0].get("posts") or []:
            try:
                tones[int(p["post_id"])] = p.get("tone")
            except (KeyError, TypeError, ValueError):
                pass
        print(f"    [{label}] {cell['key']}: постов {sc['n_posts']} тем {sc['n_themes']} "
              f"(пустых {sc['n_generic']}) core {sc['core']} related {sc['related']} "
              f"без темы {sc['zero']} neutral {sc['neutral_rate']:.0%}")
        if i < len(cells):
            time.sleep(PAUSE)
    return scores, tones


def score_tone(tags: dict, gold: dict) -> dict:
    """Недобор — по ОСНОВНОЙ метке gold, спорные — отдельной колонкой.
    Определения и обоснование — goldset_prompt_ab.score, держать синхронно."""
    strict = lenient = miss = under = false_harsh = disputed = 0
    for pid, alts in gold.items():
        got = tags.get(pid)
        if got is None:
            miss += 1
            continue
        strict += got == alts[0]
        lenient += got in alts
        under += got == "neutral" and alts[0] in HARSH
        disputed += got == "neutral" and alts[0] == "neutral" and bool(HARSH & set(alts[1:]))
        false_harsh += got in HARSH and alts == ["neutral"]
    n = len(gold)
    return {"строго%": round(strict * 100 / n, 1), "мягко%": round(lenient * 100 / n, 1),
            "недобор": under, "спорных": disputed, "ложных": false_harsh, "потеряно": miss}


def dump_report(report: dict, out_path: Path) -> None:
    """Записать сырьё ПОСЛЕ КАЖДОЙ РУКИ, аддитивно поверх уже лежащего файла.

    Прежде json писался один раз в конце main. Два свипа K (2026-07-28) от этого
    потеряны целиком: обе руки оборвались на середине и не оставили ничего, кроме
    текстового лога. Слияние с содержимым файла нужно ещё и затем, чтобы дозапуск
    одной руки в тот же --out не затирал ранее снятые (ключ — метка прогона,
    повтор той же метки перекрывает сам себя, это осознанно).

    Запись через .tmp + replace: обрыв ровно в момент записи не должен оставить
    недописанный json, из-за которого пропадёт и то, что уже снято.
    """
    out_path.parent.mkdir(parents=True, exist_ok=True)
    merged = {}
    if out_path.exists():
        try:
            merged = json.loads(out_path.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError) as error:
            print(f"    [dump] прежнее сырьё не прочиталось ({error}) — пишу заново")
    merged.update(report)
    tmp = out_path.with_name(out_path.name + ".tmp")
    tmp.write_text(json.dumps(merged, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(out_path)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("versions", nargs="*", default=["cur", "new"])
    ap.add_argument("--stand", choices=["gold", "big", "both"], default="both")
    ap.add_argument("--mode", choices=["solo", "batch"], default="solo",
                    help="solo = ячейка на запрос; batch = все ячейки одним запросом, как в бою")
    ap.add_argument("--repeat", type=int, default=1, help="повторов каждой версии (проверка стабильности)")
    ap.add_argument("--model", choices=["lite", "gemma"], default="lite",
                    help="полоса: lite = flash-lite (по умолчанию), gemma = gemma-4-31b-it")
    ap.add_argument("--chunk", default=None,
                    help="батч-режим: размеры групп ячеек через запятую, напр. 1,2,4,8. "
                         "По умолчанию — все ячейки стенда одним запросом (прежнее поведение)")
    ap.add_argument("--out", default=None, help="куда положить сырьё (по умолчанию experiments/prompt_ab_full.json)")
    ap.add_argument("--min-chars", type=int, default=0, dest="min_chars",
                    help="префильтр коротышей: не отправлять посты короче N символов "
                         "(после trim). 0 = прежнее поведение, ничего не режется")
    args = ap.parse_args()

    global MODEL, PAUSE, MIN_CHARS
    MODEL = MODELS[args.model]
    MIN_CHARS = args.min_chars
    if args.model == "gemma":
        PAUSE = PAUSE_GEMMA
    chunks = [int(k) for k in args.chunk.split(",")] if args.chunk else [None]
    print(f"модель: {MODEL} | пауза {PAUSE}s | группы ячеек: "
          f"{args.chunk if args.chunk else 'все одним запросом'}")

    versions = [v for v in args.versions if v in PROMPTS] or ["cur", "new"]
    gold_cells, gold_tone = load_gold()
    big_cells = load_big()
    if MIN_CHARS:
        print(f"префильтр коротышей: посты короче {MIN_CHARS} символов не отправляются")
        gold_cells = apply_min_chars(gold_cells, MIN_CHARS)
        big_cells = apply_min_chars(big_cells, MIN_CHARS)
        # ручную разметку сужаем до отправленного: иначе вырезанный пост попадёт
        # в score_tone как "потеряно", и префильтр будет выглядеть потерей ответа
        sent_ids = {p["post_id"] for c in gold_cells for p in c["posts"]}
        gold_tone = {pid: alts for pid, alts in gold_tone.items() if pid in sent_ids}
        print(f"    [min-chars {MIN_CHARS}] голдсет тона сужен до {len(gold_tone)} постов из 103")
    print(f"стенд gold: {len(gold_cells)} ячеек / {sum(len(c['posts']) for c in gold_cells)} постов")
    print(f"стенд big:  {len(big_cells)} ячеек / {sum(len(c['posts']) for c in big_cells)} постов "
          f"(по {BIG_CHUNK})")

    def execute(cells, prompt, label, k):
        """k=None — прежнее поведение (все ячейки одним запросом / соло по одной);
        k=int в батч-режиме — резать стенд на группы по k ячеек, группа = запрос."""
        if args.mode != "batch" or k is None:
            runner = run_batch if args.mode == "batch" else run_stand
            return runner(cells, prompt, label)
        scores, tones = [], {}
        for i in range(0, len(cells), k):
            part, part_tones = run_batch(cells[i:i + k], prompt, label)
            scores += part
            tones.update(part_tones)
            if i + k < len(cells):
                time.sleep(PAUSE)
        return scores, tones

    out_path = Path(args.out) if args.out else HERE / "prompt_ab_full.json"

    report = {}
    for version in versions:
        prompt = load_prompt(PROMPTS[version])
        for k in chunks:
            tag = f"_K{k}" if k is not None else ""
            for rep in range(args.repeat):
                suffix = f"#{rep + 1}" if args.repeat > 1 else ""
                if args.stand in ("gold", "both"):
                    label = f"{version}_gold{tag}{suffix}"
                    print(f"\n[run] {label}")
                    scores, tones = execute(gold_cells, prompt, label, k)
                    agg = M.aggregate(scores)
                    agg.update(score_tone(tones, gold_tone))
                    report[label] = {"agg": agg, "cells": scores}
                    dump_report(report, out_path)
                    time.sleep(PAUSE)
                if args.stand in ("big", "both"):
                    label = f"{version}_big{tag}{suffix}"
                    print(f"\n[run] {label}")
                    scores, _ = execute(big_cells, prompt, label, k)
                    report[label] = {"agg": M.aggregate(scores), "cells": scores}
                    dump_report(report, out_path)
                    time.sleep(PAUSE)

    dump_report(report, out_path)

    # ---- таблицы
    print("\n" + "=" * 100)
    print("ТЕМЫ И ПРИВЯЗКА")
    head = ("прогон", "тем всего", "пустых%", "неякорн%", "в полосе%", "медиана", "медиана 30+",
            "related%", "без темы%", "разброс без темы")
    print("{:<14}{:>10}{:>9}{:>10}{:>11}{:>9}{:>13}{:>10}{:>11}  {}".format(*head))
    for label, r in report.items():
        a = r["agg"]
        if not a:
            continue
        print("{:<14}{:>10}{:>9}{:>10}{:>11}{:>9}{:>13}{:>10}{:>11}  {}".format(
            label, a["themes_total"], a["generic_pct"], a["unanchored_pct"], a["band_ok_pct"],
            a["themes_median"], str(a["themes_big_median"]), a["related_pct"], a["zero_pct"],
            f"{a['zero_spread'][0]}-{a['zero_spread'][1]}%"))

    print("\nТОН И SUMMARY")
    print("{:<14}{:>9}{:>9}{:>9}{:>9}{:>9}{:>10}{:>16}{:>12}".format(
        "прогон", "строго%", "мягко%", "недобор", "спорных", "ложных", "neutral%",
        "ячеек всё-neutral", "summary брак"))
    for label, r in report.items():
        a = r["agg"]
        if not a:
            continue
        print("{:<14}{:>9}{:>9}{:>9}{:>9}{:>9}{:>10}{:>16}{:>12}".format(
            label, a.get("строго%", "—"), a.get("мягко%", "—"), a.get("недобор", "—"),
            a.get("спорных", "—"), a.get("ложных", "—"), a["neutral_pct"],
            a["all_neutral_cells"], a["summary_bad"]))

    print("\nИМЕНА ТЕМ (* = пустое по метрике)")
    for label, r in report.items():
        print(f"\n--- {label}")
        for c in r["cells"]:
            for n in c["names"]:
                print(f"   {'*' if M.is_generic_name(n) else ' '} {n}")

    print("\nSUMMARY С БРАКОМ")
    for label, r in report.items():
        for c in r["cells"]:
            if c["summary_flags"]:
                print(f"  [{label}] {','.join(c['summary_flags'])}: {c['summary'][:110]}")

    print(f"\nсырьё: {out_path}")


if __name__ == "__main__":
    main()
