"""A/B ПРАВИЛА ПРИВЯЗКИ на подсадных темах — меряет КАЧЕСТВО тем, а не форму имени.

ЗАЧЕМ. Метрика «пустое имя» ловит только форму. Она показывает, что привязок стало
МЕНЬШЕ (related 47-53% -> 16-34%), но не показывает, что оставшиеся стали
ПРАВИЛЬНЕЕ. Здесь ошибка известна по построению: в список тем ячейки подмешиваются
2 ЧУЖИЕ темы (от другого автора), и любой пост, севший на чужую тему, — ложная
привязка, читать ничего не надо.

ЧТО СРАВНИВАЕТСЯ. Один и тот же список тем и одни и те же подсадные, различается
ТОЛЬКО правило привязки:
    cur    — как в боевом промпте: related = «коснулся вскользь», «сомневаешься -> 0»;
    anchor — как в кандидате: слово-якорь темы обязано быть В ТЕКСТЕ поста.
Пass 1 (генерация настоящих тем) общий для обеих рук — иначе сравнивались бы разные
списки тем, а не правила.

МЕТРИКИ (меньше — лучше):
    planted%  доля постов, севших на ПОДСАДНЫЕ, от всех привязанных = оценка снизу
              для доли ложных привязок;
    core%     сколько из них помечены "core" (это грубые ошибки: "related" ещё можно
              отсечь порогом, "core" — уже нет);
    zero%     доля постов без темы — контроль: правило, которое просто ставит 0 всем,
              обнулит planted% и будет бесполезным.

ЗАПУСК (нужны поднятая БД и включённая прокся для Gemini):
    .venv\\Scripts\\python.exe -u -m experiments.planted_attr_ab
    .venv\\Scripts\\python.exe -u -m experiments.planted_attr_ab --cells 60
Скрипт ВОЗОБНОВЛЯЕМЫЙ: пишет прогресс после каждого запроса в
experiments/planted_attr_ab.json. Если оборвётся — просто запустите ту же команду
ещё раз, уже сделанное не переспрашивается.

Оценка времени: --cells 40 -> 40 запросов на темы + 80 на привязку = 120 запросов,
примерно 30-35 минут при паузе 13 с.
"""
import argparse
import json
import random
import re
import sys
import time
from collections import Counter, defaultdict
from pathlib import Path
from typing import Literal

import httpx
from google.genai import errors, types
from pydantic import BaseModel, Field
from sqlalchemy import func, select

from database.models.AuthorMonth import AuthorMonth
from database.uow import UnitOfWork
from LLM_posts.collect_posts import batch_posts_by_author_months
from LLM_posts.LLM_requests import client

sys.stdout.reconfigure(encoding="utf-8")

HERE = Path(__file__).resolve().parent
STATE = HERE / "planted_attr_ab.json"
MODEL = "models/gemini-3.1-flash-lite"
SEED = 42
N_PLANTED = 2
BANDS = [(5, 20, 8), (21, 50, 8), (51, 100, 8), (101, 200, 10), (201, 400, 6)]


# ------------------------------------------------------------------ схемы
class ThemeItem(BaseModel):
    id: int
    name: str


class ThemesOut(BaseModel):
    themes: list[ThemeItem] = Field(min_length=1, max_length=8)


class PostAttr(BaseModel):
    post_id: int
    theme: int
    fit: Literal["core", "related", "none"]


class AttrOut(BaseModel):
    posts: list[PostAttr]


# ------------------------------------------------------------------ промпты
THEMES_PROMPT = """
You read all posts by ONE person within ONE month on a Russian forum of the game
Enlisted (WWII). Output `themes`: 4 to 8 SPECIFIC topics this person talked about.
In Russian. Each theme: a noun phrase of 2-5 words, nominative, lowercase, naming
the SUBJECT of discussion ("нерф урона финки", not "жалуется на финку").
Narrow, concrete themes only; if two posts share a subject that is ONE theme.
Give each theme an integer id starting at 1.
Every post starts with [post_id]. You see only this person's side of the conversation.
"""

# рука 1: правило боевого промпта (related = «коснулся», сомневаешься -> 0)
ATTR_CUR = """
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

# рука 2: правило кандидата — якорь обязан быть в тексте поста
ATTR_ANCHOR = """
You read all posts by ONE person within ONE month on a Russian forum of the game
Enlisted (WWII), plus a NUMBERED LIST OF THEMES. For EVERY post decide which single
theme it is ABOUT.

Every theme has an ANCHOR: the concrete thing its name is built on — the weapon, the
vehicle, the map, the mode, the mechanic, the currency, the section of the forum.
Apply this test to each post:

  Does THIS post's own text contain the theme's anchor — that word, its inflected
  form, or an unmistakable substitute for it (ППШ for "прокачка ППШ")?

- **no** for every theme -> `theme` = 0, `fit` = "none".
- **yes**, and the post is mainly ABOUT that anchor: remove the theme and the post
  loses its point -> `theme` = that id, `fit` = "core".
- **yes**, but the post names the anchor while being mainly about something else
  -> `theme` = that id, `fit` = "related".
- **yes** for two themes -> pick the one the post is mainly about; if the post is
  equally about both, `theme` = 0.

Read that test literally. A shared mood, a shared thread or a shared enemy is not a
shared anchor: two posts angry at the same patch belong to one theme only if they are
angry about the SAME OBJECT. A post that merely feels like it belongs near a theme,
without naming its anchor, is 0 — not "related". "related" is for posts that DO name
the anchor and then talk about something else; it is not a shelf for everything that
seemed close.

- Output exactly ONE entry per input post_id. Never invent, drop or duplicate a post_id.
- The theme ids are fixed and given below; never renumber them.
"""

# рука 3: якорь + возвращённая развилка «сомневаешься -> 0».
# Замер 27.07: голый anchor даёт БОЛЬШЕ ложных привязок, чем cur (6.4% против 5.2%),
# потому что у cur эта развилка есть, а у anchor её не было. Для ТОНА её снятие было
# оправдано (схлопывание в fallback), для ПРИВЯЗКИ — нет: здесь fallback = отказ от
# догадки, а не потеря сигнала.
ATTR_ANCHOR0 = ATTR_ANCHOR.replace(
    "- **yes** for two themes -> pick the one the post is mainly about; if the post is\n"
    "  equally about both, `theme` = 0.",
    "- **yes** for two themes -> pick the one the post is mainly about; if the post is\n"
    "  equally about both, `theme` = 0.\n"
    "- Whenever you hesitate at all, write 0. A wrong theme is worse than no theme:\n"
    "  0 is the DEFAULT and is expected for MANY posts.")
assert ATTR_ANCHOR0 != ATTR_ANCHOR, "подстановка развилки не сработала"

ARMS = {"cur": ATTR_CUR, "anchor": ATTR_ANCHOR, "anchor0": ATTR_ANCHOR0}

_WORD = re.compile(r"[а-яёa-z]{4,}", re.I)


def content_words(name: str) -> set:
    return {w.lower() for w in _WORD.findall(name)}


def serialize_posts(cell) -> str:
    return "\n".join(f"[{p['post_id']}] {' '.join((p['text'] or '').split())}"
                     for p in cell["posts"])


def render_theme_list(themes) -> str:
    return "THEMES:\n" + "\n".join(f"{t['id']}. {t['name']}" for t in themes)


def call(cfg, user_text, tag, pause):
    for _ in range(8):
        try:
            resp = client.models.generate_content(model=MODEL, contents=user_text, config=cfg)
        except httpx.HTTPError as error:
            print(f"    [{tag}] httpx {type(error).__name__} -> sleep 20", flush=True)
            time.sleep(20)
            continue
        except errors.APIError as error:
            code = getattr(error, "code", None)
            wait = 60 if code == 429 else 25
            print(f"    [{tag}] APIError {code} -> sleep {wait}", flush=True)
            time.sleep(wait)
            continue
        if resp.candidates[0].finish_reason != types.FinishReason.STOP:
            print(f"    [{tag}] обрыв: {resp.candidates[0].finish_reason}", flush=True)
            return None
        time.sleep(pause)
        return resp.text
    return None


def load_state():
    if STATE.exists():
        state = json.loads(STATE.read_text(encoding="utf-8"))
        state.setdefault("cells", [])
        return state
    return {"cells": [], "themes": {}, "planted": {}, "attr": {}}


def save_state(state):
    STATE.write_text(json.dumps(state, ensure_ascii=False, indent=1), encoding="utf-8")


def pick_cells(n_scale):
    """Отбор ячеек. ВАЖНО: сортировка по id, перемешивание — сеяным Python-RNG.

    Раньше здесь был `ORDER BY random()` на стороне SQL, и seed на него не влиял:
    повторный (возобновляющий) запуск брал ДРУГИЕ ячейки, не находил их в состоянии
    и гнал всё заново, а руки оказывались посчитаны на разных выборках. Теперь выбор
    воспроизводим, и вдобавок он всё равно сохраняется в состояние (см. resolve_cells).
    """
    rng = random.Random(SEED)
    picked = []
    with UnitOfWork() as uow:
        for lo, hi, n in BANDS:
            n = max(1, round(n * n_scale))
            rows = list(uow.session.execute(
                select(AuthorMonth.id, AuthorMonth.author_id,
                       AuthorMonth.year_month, AuthorMonth.post_count)
                .where(AuthorMonth.post_count.between(lo, hi))
                .order_by(AuthorMonth.id)))
            rng.shuffle(rows)
            picked += [(r.id, r.author_id, r.year_month, r.post_count) for r in rows[:n]]
    return picked


def cells_by_ids(ids):
    """Достать (id, author_id, year_month, post_count) по списку id ячеек."""
    with UnitOfWork() as uow:
        rows = list(uow.session.execute(
            select(AuthorMonth.id, AuthorMonth.author_id,
                   AuthorMonth.year_month, AuthorMonth.post_count)
            .where(AuthorMonth.id.in_(list(ids)))))
    return [(r.id, r.author_id, r.year_month, r.post_count) for r in rows]


def resolve_cells(state, n_scale):
    """Один и тот же набор ячеек на все руки и на все перезапуски.

    Порядок: (1) сохранённый список; (2) если состояние досталось от прошлой версии
    скрипта — восстановить набор по ключам уже сгенерированных тем; (3) иначе отобрать
    заново. Во всех случаях набор кладётся в состояние.
    """
    if state.get("cells"):
        ids = [c[0] for c in state["cells"]]
        return cells_by_ids(ids)
    if state.get("themes"):
        picks = cells_by_ids([int(c) for c in state["themes"]])
        print(f"набор ячеек восстановлен по сохранённым темам: {len(picks)}", flush=True)
    else:
        picks = pick_cells(n_scale)
    state["cells"] = [[pid, aid, str(ym), pc] for pid, aid, ym, pc in picks]
    save_state(state)
    return picks


def main():
    ap = argparse.ArgumentParser(description="A/B правила привязки на подсадных темах")
    ap.add_argument("--cells", type=int, default=40, help="сколько ячеек всего (по умолчанию 40)")
    ap.add_argument("--pause", type=int, default=13, help="пауза между запросами, сек")
    ap.add_argument("--reset", action="store_true", help="начать заново, стереть прогресс")
    args = ap.parse_args()

    if args.reset and STATE.exists():
        STATE.unlink()
    state = load_state()

    base_total = sum(n for _, _, n in BANDS)
    picks = resolve_cells(state, args.cells / base_total)
    meta = {p[0]: {"post_count": p[3], "month": str(p[2])} for p in picks}
    cells = batch_posts_by_author_months([(pid, aid, ym, 0, 0) for pid, aid, ym, _ in picks])
    cell_by_id = {c["cell_id"]: c for c in cells}
    print(f"ячеек {len(cells)}, постов {sum(len(c['posts']) for c in cells)}", flush=True)
    done_t = len(state["themes"])
    done_a = sum(len(v) for v in state["attr"].values())
    if done_t or done_a:
        print(f"продолжаю: тем уже есть {done_t}, привязок {done_a}", flush=True)

    cfg_themes = types.GenerateContentConfig(
        system_instruction=THEMES_PROMPT, temperature=0,
        response_mime_type="application/json", response_schema=ThemesOut,
        thinking_config=types.ThinkingConfig(thinking_budget=0))

    # ---- проход 1: настоящие темы (общие для обеих рук)
    for i, cell in enumerate(cells, 1):
        cid = str(cell["cell_id"])
        if cid in state["themes"]:
            continue
        raw = call(cfg_themes, serialize_posts(cell), f"themes {cid}", args.pause)
        if raw is None:
            print(f"  ячейка {cid}: темы не получены, пропуск", flush=True)
            continue
        try:
            themes = [{"id": int(t["id"]), "name": t["name"]} for t in json.loads(raw)["themes"]]
        except (json.JSONDecodeError, KeyError, TypeError, ValueError):
            print(f"  ячейка {cid}: плохой JSON тем, пропуск", flush=True)
            continue
        state["themes"][cid] = themes
        save_state(state)
        print(f"  [{i}/{len(cells)}] темы {cid}: {[t['name'] for t in themes]}", flush=True)

    # ---- подсадные: фиксируем один раз, чтобы обе руки видели одно и то же
    pool = [(cid, t["name"]) for cid, ths in state["themes"].items() for t in ths]
    rng = random.Random(SEED + 1)
    for cid, ths in state["themes"].items():
        if cid in state["planted"]:
            continue
        mine = set().union(*[content_words(t["name"]) for t in ths]) if ths else set()
        month = meta.get(int(cid), {}).get("month")
        same = [nm for dc, nm in pool if dc != cid
                and meta.get(int(dc), {}).get("month") == month
                and not (content_words(nm) & mine)]
        other = [nm for dc, nm in pool if dc != cid
                 and meta.get(int(dc), {}).get("month") != month
                 and not (content_words(nm) & mine)]
        rng.shuffle(same)
        rng.shuffle(other)
        names, seen = [], set()
        for nm in same + other:
            if nm in seen:
                continue
            seen.add(nm)
            names.append(nm)
            if len(names) >= N_PLANTED:
                break
        if not names:
            continue
        combined = [t["name"] for t in ths] + names
        rng.shuffle(combined)
        fixed = [{"id": i + 1, "name": nm} for i, nm in enumerate(combined)]
        state["planted"][cid] = {"fixed": fixed,
                                 "planted_ids": [t["id"] for t in fixed if t["name"] in set(names)]}
        save_state(state)

    # ---- проход 2: привязка, обе руки на одном и том же списке тем
    for arm, prompt in ARMS.items():
        state["attr"].setdefault(arm, {})
        cfg = types.GenerateContentConfig(
            system_instruction=prompt, temperature=0,
            response_mime_type="application/json", response_schema=AttrOut,
            thinking_config=types.ThinkingConfig(thinking_budget=0))
        todo = [c for c in state["planted"] if c not in state["attr"][arm]]
        print(f"\n[{arm}] осталось привязать ячеек: {len(todo)}", flush=True)
        for cid in todo:
            cell = cell_by_id.get(int(cid))
            if cell is None:
                continue
            user = render_theme_list(state["planted"][cid]["fixed"]) + "\n\nPOSTS:\n" + serialize_posts(cell)
            raw = call(cfg, user, f"{arm} {cid}", args.pause)
            if raw is None:
                print(f"  ячейка {cid}: привязка не получена, пропуск", flush=True)
                continue
            try:
                got = json.loads(raw)["posts"]
            except (json.JSONDecodeError, KeyError, TypeError):
                print(f"  ячейка {cid}: плохой JSON привязки, пропуск", flush=True)
                continue
            sent = {p["post_id"] for p in cell["posts"]}
            state["attr"][arm][cid] = [p for p in got if p.get("post_id") in sent]
            save_state(state)
            pl = set(state["planted"][cid]["planted_ids"])
            hits = sum(1 for p in state["attr"][arm][cid] if p.get("theme") in pl)
            print(f"  [{arm}] {cid} ({meta.get(int(cid), {}).get('post_count')}п): "
                  f"на подсадных {hits}", flush=True)

    report(state, meta)


def report(state, meta):
    print("\n" + "=" * 84)
    print(f"{'рука':<10}{'ячеек':>8}{'постов':>9}{'привязано':>12}"
          f"{'planted%':>11}{'из них core%':>14}{'zero%':>9}")
    summary = {}
    for arm in ARMS:
        cells = state["attr"].get(arm, {})
        n_posts = attached = planted = planted_core = zero = 0
        by_band = defaultdict(lambda: [0, 0])
        for cid, posts in cells.items():
            pl = set(state["planted"][cid]["planted_ids"])
            pc = meta.get(int(cid), {}).get("post_count", 0)
            band = next((f"{lo}-{hi}" for lo, hi, _ in BANDS if lo <= pc <= hi), "?")
            for p in posts:
                n_posts += 1
                theme = p.get("theme") or 0
                if theme == 0:
                    zero += 1
                    continue
                attached += 1
                by_band[band][1] += 1
                if theme in pl:
                    planted += 1
                    by_band[band][0] += 1
                    if p.get("fit") == "core":
                        planted_core += 1

        def pct(a, b):
            return round(a * 100 / b, 1) if b else 0.0

        summary[arm] = {"cells": len(cells), "posts": n_posts, "attached": attached,
                        "planted_pct": pct(planted, attached),
                        "planted_core_pct": pct(planted_core, planted),
                        "zero_pct": pct(zero, n_posts),
                        "by_band": {k: pct(v[0], v[1]) for k, v in sorted(by_band.items())}}
        s = summary[arm]
        print(f"{arm:<10}{s['cells']:>8}{s['posts']:>9}{s['attached']:>12}"
              f"{s['planted_pct']:>11}{s['planted_core_pct']:>14}{s['zero_pct']:>9}")

    print("\nposted% по бэндам (доля ложных привязок среди привязанных):")
    bands = sorted({b for a in summary.values() for b in a["by_band"]})
    print(f"{'рука':<10}" + "".join(f"{b:>12}" for b in bands))
    for arm, s in summary.items():
        print(f"{arm:<10}" + "".join(f"{s['by_band'].get(b, '—'):>12}" for b in bands))

    print("\nplanted% — доля постов, севших на ЧУЖУЮ тему, от всех привязанных.")
    print("Меньше — лучше. zero% нужен как контроль: рука, которая просто всем ставит 0,")
    print("обнулит planted% и при этом будет бесполезной.")
    (HERE / "planted_attr_ab_summary.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"\nсводка: {HERE / 'planted_attr_ab_summary.json'}")
    print(f"сырьё:  {STATE}")


if __name__ == "__main__":
    main()
