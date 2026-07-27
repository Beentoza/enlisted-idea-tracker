r"""
ПРОБНИК ПОДСАДНЫХ ТЕМ (negative control) — меряет долю ЛОЖНЫХ привязок пост->тема
БЕЗ ручной разметки.

ИДЕЯ. Берём ячейку (все посты автора за месяц). Прогон 1 генерит её НАСТОЯЩИЕ темы.
Прогон 2 отдаёт модели ФИКСИРОВАННЫЙ список тем = настоящие + 2 ПОДСАДНЫЕ (взяты у
ДРУГОГО автора, по возможности того же месяца) и просит только привязать каждый пост
к номеру темы (0 = ни к одной). Подсадная тема заведомо не про этого автора -> любой
пост, привязанный к ней, — ложная привязка ПО ПОСТРОЕНИЮ, читать ничего не надо.

ЧТО МЕРЯЕМ (агрегат по всем ячейкам):
  planted_rate = посты на подсадных / посты на всех темах (≈ нижняя оценка FP-доли)
  zero_rate    = доля постов, ушедших в 0 (пользуется ли модель отказом)
  max_theme_share = крупнейшая тема / привязанных (магнит-темы)
  fit подсадных: core vs related (если ложные привязки в основном "related" — порог fit их снимет)

ВАЖНО про режим. Прогон 2 работает в attribution-only (список тем ДАН), а в бою модель
темы генерит сама. Это осознанное отклонение: только так у подсадной темы есть
ГАРАНТИРОВАННО известный «неправильный» статус. Смещение консервативное — если модель
устоит здесь (темы того же месяца, того же патча = максимально похожие), в бою устоит тем более.
Оговорка: подсадная может СЛУЧАЙНО совпасть с реальной темой автора (оба ругали один нерф) —
тогда «ложная» привязка на деле верная, и оценка FP ЗАВЫШЕНА. Это тоже в нашу пользу
(смещает против нас). Частичная защита — guard по общему слову ниже.

Запуск (БД должна быть поднята):
  set PYTHONIOENCODING=utf-8
  .venv\Scripts\python.exe -u -m experiments.planted_themes_probe
Артефакт: experiments/out_planted_probe.json
"""
import json, time, random, re
from typing import Literal

import httpx
from pydantic import BaseModel, Field
from sqlalchemy import select, func
from google.genai import types, errors

from database.uow import UnitOfWork
from database.models.AuthorMonth import AuthorMonth
from LLM_posts.collect_posts import batch_posts_by_author_months
from LLM_posts.LLM_requests import client

MODEL = "models/gemini-3.1-flash-lite"
OUT = "experiments/out_planted_probe.json"
PAUSE = 20                      # пауза между запросами (RPM 5 у lite = 12с минимум, 20 с запасом)
N_PLANTED = 2                   # сколько подсадных тем подмешиваем
SEED = 42

# (lo, hi, сколько ячеек) — бэнды по ЧИСЛУ ПОСТОВ. Упор на размеры, где инвариант
# count-in==out держится (≤~100 постов) = ЧИСТЫЙ сигнал ложных привязок; крупные
# представлены меньше (там single-pass дропает, число ориентировочное до окон).
# Итого ~80 ячеек. 80×2 прохода = 160 запросов ≈ 55 мин при PAUSE=20, влезает в RPD 500.
BANDS = [
    (5,   20,  20),
    (21,  50,  20),
    (51,  100, 20),
    (101, 200, 12),
    (201, 400, 5),
    (401, 900, 3),
]

def band_label(pc):
    for lo, hi, _ in BANDS:
        if lo <= pc <= hi:
            return f"{lo}-{hi}"
    return "other"

# ------------------------------------------------------------------ schemas
class ThemeItem(BaseModel):
    id: int
    name: str

class ThemesOut(BaseModel):
    themes: list[ThemeItem] = Field(min_length=1, max_length=8)

class PostAttr(BaseModel):
    post_id: int
    theme: int                              # 0 = ни к одной
    fit: Literal["core", "related", "none"] # none <=> theme==0

class AttrOut(BaseModel):
    posts: list[PostAttr]

# ------------------------------------------------------------------ prompts
THEMES_PROMPT = """
You read all posts by ONE person within ONE month on a Russian forum of the game
Enlisted (WWII). Output `themes`: 4 to 8 SPECIFIC topics this person talked about.
In Russian. Each theme: a noun phrase of 2-5 words, nominative, lowercase, naming
the SUBJECT of discussion ("нерф урона финки", not "жалуется на финку").
Generic words ("баланс", "оружие", "игра", "обновление") are FORBIDDEN — always say
WHAT exactly. Narrow, concrete themes only; if two posts share a subject that is ONE
theme. Give each theme an integer id starting at 1.
Every post starts with [post_id]. You see only this person's side of the conversation.
"""

ATTR_PROMPT = """
You read all posts by ONE person within ONE month on a Russian forum of the game
Enlisted (WWII), plus a NUMBERED LIST OF THEMES. For EVERY post decide which single
theme it is ABOUT.

Rules:
- `theme` = the id of the ONE theme the post is genuinely about.
- `theme` = 0 means the post is about NONE of the listed themes. This is the DEFAULT
  and is expected for MANY posts: short replies ("+1", "согласен"), jokes, chit-chat,
  and anything only loosely touching a theme. When unsure, choose 0. Do NOT force a
  post onto a theme it merely brushes against — a wrong theme is worse than 0.
- `fit` = "core" if the post is directly and mainly about that theme; "related" if it
  only touches it. Use "none" when theme = 0.
- Output exactly ONE entry per input post_id. Never invent, drop or duplicate a post_id.
- The theme ids are fixed and given below; never renumber them.
"""

CFG_THEMES = types.GenerateContentConfig(
    system_instruction=THEMES_PROMPT, temperature=0,
    response_mime_type="application/json", response_schema=ThemesOut,
    thinking_config=types.ThinkingConfig(thinking_budget=0),
)

# ------------------------------------------------------------------ helpers
_WORD = re.compile(r"[а-яёa-z]{4,}", re.I)

def content_words(name: str) -> set:
    return {w.lower() for w in _WORD.findall(name)}

def serialize_posts(cell) -> str:
    lines = []
    for p in cell["posts"]:
        text = " ".join((p["text"] or "").split())
        lines.append(f"[{p['post_id']}] {text}")
    return "\n".join(lines)

def render_theme_list(themes) -> str:
    return "THEMES:\n" + "\n".join(f"{t['id']}. {t['name']}" for t in themes)

def call(cfg, user_text, tag):
    """Один запрос с ретраем (как в LLM_requests.compress, но локально и просто)."""
    for _ in range(8):
        try:
            resp = client.models.generate_content(model=MODEL, contents=user_text, config=cfg)
        except httpx.HTTPError as e:
            print(f"    [{tag}] httpx {type(e).__name__} -> sleep 20", flush=True); time.sleep(20); continue
        except errors.APIError as e:
            code = getattr(e, "code", None)
            wait = 60 if code == 429 else 20
            print(f"    [{tag}] APIError {code} -> sleep {wait}", flush=True); time.sleep(wait); continue
        if resp.candidates[0].finish_reason != types.FinishReason.STOP:
            print(f"    [{tag}] bad finish {resp.candidates[0].finish_reason}", flush=True); return None, None
        return resp.text, resp.usage_metadata
    return None, None

# ------------------------------------------------------------------ pick cells
def pick_cells():
    rng = random.Random(SEED)
    picked = []
    with UnitOfWork() as uow:
        for lo, hi, n in BANDS:
            rows = list(uow.session.execute(
                select(AuthorMonth.id, AuthorMonth.author_id, AuthorMonth.year_month, AuthorMonth.post_count)
                .where(AuthorMonth.post_count.between(lo, hi))
                .order_by(func.random()).limit(n * 3)
            ))
            for r in rows[:n]:
                picked.append((r.id, r.author_id, r.year_month, r.post_count))
    print(f"picked {len(picked)} cells: " + ", ".join(f"{p[0]}({p[3]}p,{p[2]})" for p in picked), flush=True)
    return picked

# ------------------------------------------------------------------ main
def main():
    picks = pick_cells()
    meta = {p[0]: {"post_count": p[3], "month": str(p[2])} for p in picks}
    tuples = [(pid, aid, ym, 0, 0) for pid, aid, ym, _ in picks]
    cells = batch_posts_by_author_months(tuples)          # [{cell_id, posts:[{post_id,text}]}]
    cell_by_id = {c["cell_id"]: c for c in cells}

    # --- ПРОГОН 1: настоящие темы каждой ячейки ---
    real_themes = {}   # cell_id -> [{id,name}]
    for c in cells:
        cid = c["cell_id"]
        user = serialize_posts(c)
        raw, usage = call(CFG_THEMES, user, f"themes {cid}")
        if raw is None:
            print(f"cell {cid}: themes FAILED, skip", flush=True); continue
        try:
            th = json.loads(raw)["themes"]
        except Exception:
            print(f"cell {cid}: themes bad json, skip", flush=True); continue
        real_themes[cid] = [{"id": int(t["id"]), "name": t["name"]} for t in th]
        print(f"cell {cid}: {len(real_themes[cid])} real themes -> {[t['name'] for t in real_themes[cid]]}", flush=True)
        time.sleep(PAUSE)

    # общий пул тем для подсадки: (cell_id, name) от ВСЕХ ячеек (чужие по построению)
    pool = [(cid, t["name"]) for cid, ths in real_themes.items() for t in ths]

    rng = random.Random(SEED + 1)
    results = []

    # --- ПРОГОН 2: привязка с подсадными ---
    for cid, ths in real_themes.items():
        month = meta[cid]["month"]
        my_words = set().union(*[content_words(t["name"]) for t in ths]) if ths else set()

        # кандидаты в подсадные: чужая ячейка; сперва тот же месяц; guard по общему слову
        same_month = [(dc, nm) for dc, nm in pool if dc != cid and meta.get(dc, {}).get("month") == month
                      and not (content_words(nm) & my_words)]
        other = [(dc, nm) for dc, nm in pool if dc != cid and meta.get(dc, {}).get("month") != month
                 and not (content_words(nm) & my_words)]
        rng.shuffle(same_month); rng.shuffle(other)
        planted_names, seen = [], set()
        for _, nm in same_month + other:
            if nm in seen:
                continue
            seen.add(nm); planted_names.append(nm)
            if len(planted_names) >= N_PLANTED:
                break
        if not planted_names:
            print(f"cell {cid}: нет подсадных-кандидатов, skip", flush=True); continue

        # фиксированный список = настоящие + подсадные, перенумеровать 1..K, запомнить подсадные id
        combined = [t["name"] for t in ths] + planted_names
        rng.shuffle(combined)
        fixed = [{"id": i + 1, "name": nm} for i, nm in enumerate(combined)]
        planted_ids = {t["id"] for t in fixed if t["name"] in set(planted_names)}

        cfg_attr = types.GenerateContentConfig(
            system_instruction=ATTR_PROMPT, temperature=0,
            response_mime_type="application/json", response_schema=AttrOut,
            thinking_config=types.ThinkingConfig(thinking_budget=0),
        )
        cell = cell_by_id[cid]
        user = render_theme_list(fixed) + "\n\nPOSTS:\n" + serialize_posts(cell)
        raw, usage = call(cfg_attr, user, f"attr {cid}")
        time.sleep(PAUSE)
        if raw is None:
            print(f"cell {cid}: attr FAILED, skip", flush=True); continue
        try:
            got = json.loads(raw)["posts"]
        except Exception:
            print(f"cell {cid}: attr bad json, skip", flush=True); continue

        sent_ids = {p["post_id"] for p in cell["posts"]}
        got_ids = [p["post_id"] for p in got]
        valid = [p for p in got if p["post_id"] in sent_ids]
        count_ok = (sorted(got_ids) == sorted(sent_ids))     # инвариант count in==out

        attributed = [p for p in valid if p.get("theme", 0) != 0]
        attributed_core = [p for p in attributed if p.get("fit") == "core"]
        planted_hits = [p for p in attributed if p["theme"] in planted_ids]
        planted_core = [p for p in planted_hits if p.get("fit") == "core"]
        zero = [p for p in valid if p.get("theme", 0) == 0]
        # распределение по темам
        dist = {}
        for p in attributed:
            dist[p["theme"]] = dist.get(p["theme"], 0) + 1
        max_share = (max(dist.values()) / len(attributed)) if attributed else 0.0
        planted_fit = {"core": 0, "related": 0, "none": 0}
        for p in planted_hits:
            planted_fit[p.get("fit", "none")] = planted_fit.get(p.get("fit", "none"), 0) + 1

        row = {
            "cell_id": cid, "post_count": meta[cid]["post_count"], "month": month,
            "band": band_label(meta[cid]["post_count"]),
            "n_real": len(ths), "planted_names": planted_names,
            "count_invariant_ok": count_ok,
            "posts_valid": len(valid), "attributed": len(attributed),
            "attributed_core": len(attributed_core), "zero": len(zero),
            "planted_hits": len(planted_hits), "planted_core": len(planted_core),
            "planted_rate": round(len(planted_hits) / len(attributed), 4) if attributed else 0.0,
            "planted_rate_core": round(len(planted_core) / len(attributed_core), 4) if attributed_core else 0.0,
            "zero_rate": round(len(zero) / len(valid), 4) if valid else 0.0,
            "max_theme_share": round(max_share, 4),
            "planted_fit": planted_fit,
            "fixed_themes": fixed, "planted_ids": sorted(planted_ids),
        }
        results.append(row)
        dump(results)                                    # чекпоинт после КАЖДОЙ ячейки
        print(f"cell {cid} [{row['band']}]: attr={len(attributed)} zero={len(zero)} "
              f"PLANTED={len(planted_hits)}(core {len(planted_core)}) rate={row['planted_rate']} "
              f"core_rate={row['planted_rate_core']} max_share={row['max_theme_share']} inv_ok={count_ok}", flush=True)

    dump(results)
    agg = compute_agg(results)
    print("\n===== AGGREGATE =====", flush=True)
    print(json.dumps(agg, ensure_ascii=False, indent=2), flush=True)
    print(f"\nartifact -> {OUT}", flush=True)


def _rate(hits, denom):
    return round(hits / denom, 4) if denom else None


def compute_agg(results):
    """Агрегат: overall, ТОЛЬКО core (fit), ТОЛЬКО inv_ok=True (чистые ячейки), и по бэндам."""
    def block(rows):
        attr = sum(r["attributed"] for r in rows)
        attr_core = sum(r["attributed_core"] for r in rows)
        planted = sum(r["planted_hits"] for r in rows)
        planted_core = sum(r["planted_core"] for r in rows)
        valid = sum(r["posts_valid"] for r in rows)
        zero = sum(r["zero"] for r in rows)
        return {
            "cells": len(rows),
            "planted_rate": _rate(planted, attr),           # ложные / все привязки
            "planted_rate_core": _rate(planted_core, attr_core),  # ложные / привязки с fit=core
            "zero_rate": _rate(zero, valid),
            "attributed": attr, "attributed_core": attr_core,
            "planted_hits": planted, "planted_core": planted_core,
            "valid_posts": valid,
        }
    clean = [r for r in results if r["count_invariant_ok"]]     # ячейки, которые пайплайн ПРИНЯЛ бы
    dirty = [r for r in results if not r["count_invariant_ok"]]
    by_band = {}
    for lo, hi, _ in BANDS:
        lbl = f"{lo}-{hi}"
        rows = [r for r in results if r["band"] == lbl]
        if rows:
            by_band[lbl] = block(rows)
    return {
        "overall": block(results),
        "clean_inv_ok": block(clean),      # ГЛАВНОЕ: ложные привязки на принимаемых ячейках
        "dirty_inv_broken": block(dirty),  # где single-pass дропнул (ориентировочно, до окон)
        "by_band": by_band,
        "inv_ok_share": round(len(clean) / len(results), 3) if results else None,
    }


def dump(results):
    with open(OUT, "w", encoding="utf-8") as f:
        json.dump({"model": MODEL, "aggregate": compute_agg(results), "per_cell": results},
                  f, ensure_ascii=False, indent=2)


if __name__ == "__main__":
    main()
