"""Раздельная схема против совмещённой — три руки на одном стенде, одна модель.

ВОПРОС. Идея Кирилла: гнать тон одним промптом, а темы/сводку/привязку другим.
На lite замерена только ПОЛОВИНА — проход тона (недобор резких в батче 11 -> 6,
строго 88.3 -> 91.3). Вторая половина, «темы без тона», 27.07 легла в исчерпанную
дневную квоту lite (500/500). Здесь обе половины меряются на гемме, у которой
своя квота (14400 запросов в день).

ТРИ РУКИ, все на одних и тех же ячейках, подряд, в одном запуске:

    full    prompt_new6.txt          темы + сводка + привязка + тон  (как сейчас)
    tone    prompt_tone.txt          только тон
    themes  prompt_new6_notone.txt   только темы + сводка + привязка

Сравнения, ради которых это гонится:
    тон:   full против tone     — теряет ли тон от соседства с темами
    темы:  full против themes   — теряет ли что-то тема, когда тон убран
Ни один параметр не должен просесть — это и проверяем.

ЧЕГО ЭТОТ ЗАМЕР НЕ ДАЁТ. Абсолютные числа геммы НЕ сопоставимы с ранее снятыми
на lite: на голдсете гемма даёт 72.8% строго против 91.3% у lite и теряет посты
(17 из 103 в замере 27.07). Здесь смысл только в РАЗНИЦЕ МЕЖДУ РУКАМИ, которая
меряется внутри одной модели и одного запуска. Это проверка тенденции, а не
замена прогону на lite.

    .venv\\Scripts\\python.exe -u -m experiments.split_three_arms
    .venv\\Scripts\\python.exe -u -m experiments.split_three_arms --model lite
    .venv\\Scripts\\python.exe -u -m experiments.split_three_arms --arms full tone
"""
import argparse
import csv
import json
import sys
import time
from collections import Counter, defaultdict
from pathlib import Path
from typing import Literal

import httpx
from google.genai import errors, types
from pydantic import BaseModel, Field

from LLM_posts.LLM_requests import client, serialize
from experiments import prompt_metrics as M

sys.stdout.reconfigure(encoding="utf-8")

HERE = Path(__file__).resolve().parent
PROD = HERE.parent / "LLM_posts"
MODELS = {"gemma": "models/gemma-4-31b-it", "lite": "models/gemini-3.1-flash-lite"}
# гемма упирается во ВХОДНЫЕ токены (~14k/мин) и генерирует медленно
PAUSE = {"gemma": 20, "lite": 13}
HARSH = {"challenge", "condescend", "dismiss"}

Tone = Literal["neutral", "friendly", "deescalate", "challenge",
               "condescend", "dismiss", "mock_dev"]
Fit = Literal["core", "related", "none"]


class ThemeItem(BaseModel):
    id: int
    name: str


class PostFull(BaseModel):
    post_id: int
    tone: Tone
    theme: int
    fit: Fit


class PostTone(BaseModel):
    post_id: int
    tone: Tone


class PostTheme(BaseModel):
    post_id: int
    theme: int
    fit: Fit


def _themed_out(post_model):
    """Схема руки, у которой есть темы и сводка."""
    class Cell(BaseModel):
        cell_id: int
        themes: list[ThemeItem] = Field(max_length=8)
        summary: str
        posts: list[post_model]

    class Out(BaseModel):
        cells: list[Cell]

    return Out


def _tone_out():
    """Схема руки тона: ни тем, ни сводки — только теги."""
    class Cell(BaseModel):
        cell_id: int
        posts: list[PostTone]

    class Out(BaseModel):
        cells: list[Cell]

    return Out


# Схема руки = схема её промпта. Если оставить в руке `tone` поле темы (или
# наоборот), рука будет мерить не «промпт без тона», а «промпт без тона со
# схемой, которая тон всё равно требует» — то есть не то, что мы разделяем.
# Все три промпта переехали в LLM_posts/_archive: боевой прогон идёт по
# prompt.txt, а эти три — материал этого стенда и больше ничей.
ARCH = PROD / "_archive"
ARMS = {
    "full":   (ARCH / "prompt_new6.txt",        _themed_out(PostFull),  True,  True),
    "tone":   (ARCH / "prompt_tone.txt",        _tone_out(),            True,  False),
    "themes": (ARCH / "prompt_new6_notone.txt", _themed_out(PostTheme), False, True),
}   # путь, схема, есть_тон, есть_темы


def load_gold():
    """8 ячеек голдсета + ручная разметка тона (единственная линейка для тона)."""
    cells, gold = defaultdict(list), {}
    with (HERE / "goldset_manual.tsv").open(encoding="utf-8-sig", newline="") as f:
        for row in csv.DictReader(f, delimiter="\t"):
            pid = int(row["post_id"])
            cells[row["ячейка"]].append((pid, row["текст"]))
            gold[pid] = [t.strip() for t in row["gold_тон"].split("|") if t.strip()]
    ordered = [{"cell_id": i, "key": k, "posts": [{"post_id": p, "text": t} for p, t in v]}
               for i, (k, v) in enumerate(cells.items(), 1)]
    return ordered, gold


def ask(cells, prompt, schema, model):
    cfg = dict(system_instruction=prompt, temperature=0,
               response_mime_type="application/json", response_schema=schema)
    if "gemma" not in model:
        cfg["thinking_config"] = types.ThinkingConfig(thinking_budget=0)
    config = types.GenerateContentConfig(**cfg)
    payload = [{"cell_id": c["cell_id"], "posts": c["posts"]} for c in cells]
    for _ in range(4):
        try:
            if "gemma" in model:
                # гемма медленная: нестримовый коннект висит без байтов и рвётся
                parts = [ch.text for ch in client.models.generate_content_stream(
                    model=model, contents=serialize(payload), config=config) if ch.text]
                raw = "".join(parts)
            else:
                raw = client.models.generate_content(
                    model=model, contents=serialize(payload), config=config).text
            return json.loads(raw)["cells"]
        except (httpx.HTTPError, errors.APIError) as error:
            print(f"      {type(error).__name__} {getattr(error, 'code', '')} -> sleep 25", flush=True)
            time.sleep(25)
        except (json.JSONDecodeError, KeyError, TypeError) as error:
            print(f"      плохой JSON ({type(error).__name__}) -> ретрай", flush=True)
            time.sleep(8)
    return []


def run_arm(cells, arm, model):
    """Соло: одна ячейка — один запрос. Гемма на многоячеечных пачках сыпется."""
    path, schema, has_tone, has_themes = ARMS[arm]
    prompt = path.read_text(encoding="utf-8")
    scores, tags = [], {}
    for i, cell in enumerate(cells, 1):
        got = ask([cell], prompt, schema, MODELS[model])
        answer = next((c for c in got if c.get("cell_id") == cell["cell_id"]), None)
        if answer is None:
            print(f"    [{arm}] {cell['key']}: не вернулась", flush=True)
            continue
        posts = answer.get("posts") or []
        for p in posts:
            try:
                if has_tone:
                    tags[int(p["post_id"])] = p.get("tone")
                p.setdefault("tone", "—")       # score_cell всегда ждёт поле tone
            except (KeyError, TypeError, ValueError):
                pass
        if has_themes:
            sc = M.score_cell(answer, cell["posts"])
            sc["key"] = cell["key"]
            scores.append(sc)
            print(f"    [{arm}] {cell['key']}: постов {sc['n_posts']}/{sc['n_returned']} "
                  f"тем {sc['n_themes']} (пустых {sc['n_generic']}) core {sc['core']} "
                  f"related {sc['related']} без темы {sc['zero']} "
                  f"брак-сводки {len(sc['summary_flags'])}", flush=True)
        else:
            print(f"    [{arm}] {cell['key']}: постов {len(cell['posts'])}/{len(posts)}", flush=True)
        if i < len(cells):
            time.sleep(PAUSE[model])
    return scores, tags


def score_tone(tags, gold):
    strict = lenient = miss = under = false_harsh = 0
    for pid, alts in gold.items():
        got = tags.get(pid)
        if got is None:
            miss += 1
            continue
        strict += got == alts[0]
        lenient += got in alts
        under += got == "neutral" and bool(HARSH & set(alts))
        false_harsh += got in HARSH and alts == ["neutral"]
    n = len(gold)
    real = [t for t in tags.values() if t]
    return {"строго%": round(strict * 100 / n, 1), "мягко%": round(lenient * 100 / n, 1),
            "недобор": under, "ложных": false_harsh, "потеряно": miss,
            "neutral%": round(sum(1 for t in real if t == "neutral") * 100 / max(len(real), 1), 1)}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--model", choices=list(MODELS), default="gemma")
    ap.add_argument("--arms", nargs="*", default=list(ARMS))
    args = ap.parse_args()
    arms = [a for a in args.arms if a in ARMS] or list(ARMS)

    cells, gold = load_gold()
    n_harsh = sum(1 for a in gold.values() if HARSH & set(a))
    print(f"модель {MODELS[args.model]}, голдсет: {len(cells)} ячеек / {len(gold)} постов, "
          f"резких {n_harsh}")
    for arm in arms:
        path = ARMS[arm][0]
        print(f"  рука {arm:<7} {path.name:<24} {len(path.read_text(encoding='utf-8')):>6} знаков")
    print()

    tone_report, theme_report, raw = {}, {}, {}
    for arm in arms:
        print(f"[{arm}]", flush=True)
        scores, tags = run_arm(cells, arm, args.model)
        if tags:
            tone_report[arm] = score_tone(tags, gold)
        if scores:
            agg = M.aggregate(scores)
            agg["joined_names"] = sum(1 for s in scores for n in s["names"] if " и " in f" {n} ")
            theme_report[arm] = agg
            raw[arm] = scores
        time.sleep(PAUSE[args.model])

    print("\n" + "=" * 78)
    print(f"ТОН — линейка голдсета, {n_harsh} резких из {len(gold)}")
    print(f"{'рука':<10}{'строго%':>9}{'мягко%':>9}{'недобор':>9}{'ложных':>8}"
          f"{'потеряно':>10}{'neutral%':>10}")
    for arm, r in tone_report.items():
        print(f"{arm:<10}{r['строго%']:>9}{r['мягко%']:>9}{r['недобор']:>9}"
              f"{r['ложных']:>8}{r['потеряно']:>10}{r['neutral%']:>10}")
    if {"full", "tone"} <= tone_report.keys():
        d = tone_report["tone"]["недобор"] - tone_report["full"]["недобор"]
        s = round(tone_report["tone"]["строго%"] - tone_report["full"]["строго%"], 1)
        print(f"\n  разделение против совмещённого: строго {s:+}, недобор {d:+}")

    print("\n" + "=" * 78)
    print("ТЕМЫ, СВОДКА, ПРИВЯЗКА")
    rows = [("ячеек", "cells"), ("постов вернулось", "posts"), ("тем всего", "themes_total"),
            ("медиана тем", "themes_median"), ("пустых имён %", "generic_pct"),
            ("неякорных имён %", "unanchored_pct"), ("имён с «и»", "joined_names"),
            ("в полосе %", "band_ok_pct"), ("related %", "related_pct"),
            ("без темы %", "zero_pct"), ("брак сводок", "summary_bad")]
    print(f"{'метрика':<22}{'full':>10}{'themes':>10}{'разница':>12}")
    for label, key in rows:
        a, b = theme_report.get("full", {}).get(key), theme_report.get("themes", {}).get(key)
        if a is None or b is None:
            continue
        delta = round(b - a, 1) if isinstance(a, (int, float)) else ""
        print(f"{label:<22}{a:>10}{b:>10}{str(delta):>12}")

    print("\nИМЕНА ТЕМ (* = пустое по метрике)")
    for arm, scores in raw.items():
        print(f"--- {arm}")
        for s in scores:
            for n in s["names"]:
                print(f"   {'*' if M.is_generic_name(n) else ' '} {n}")

    print("\nдля справки, те же руки на lite (27.07, голдсет):")
    print("  full   соло  строго 91.3  недобор 6   |  батч  строго 88.3  недобор 11")
    print("  tone   соло  строго 83.5  недобор 2   |  батч  строго 91.3  недобор 6")
    print("  themes — не замерена, прогон лёг в квоту")

    out = HERE / f"split_three_arms_{args.model}.json"
    out.write_text(json.dumps({"тон": tone_report, "темы": theme_report, "ячейки": raw},
                              ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"\nсырьё: {out}")


if __name__ == "__main__":
    main()
