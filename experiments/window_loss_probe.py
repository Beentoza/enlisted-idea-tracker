"""Замер 3: где начинаются потери постов при росте окна запроса.

ОСЬ ОДНА — число постов в запросе. Ячейка тут всегда ОДНА (cell_id=1), поэтому
ось «число ячеек» (замер 2) сюда не подмешивается.

Две известные точки: 467 постов = 0.6% потерь, 495 постов = MAX_TOKENS с выходом
65 521 при предсказании формулы 14 329 — то есть на 495 модель ушла в разгон, а не
упёрлась в бюджет. Стенд гоняет окна 300/400/500 по 6 реальным ячейкам и меряет,
где петля начинается.

БД: только SELECT. Ячейки берутся детерминированно (никакого random()).

    .venv/bin/python -u -m experiments.window_loss_probe
    .venv/bin/python -u -m experiments.window_loss_probe --windows 300,400
    .venv/bin/python -u -m experiments.window_loss_probe --model gemma --windows 100,150,200,250

Сырьё пишется в experiments/runs_<сегодня>/window_loss_raw.json и НЕ затирает
существующий файл без --force: до 2026-07-30 каталог был захардкожен на
runs_2026-07-28, и любой повторный запуск уносил сырьё, на котором стоит
решение GEMINI_TOKENS_OUTPUT = 9_000.
"""
import argparse
import datetime
import json
import sys
import time
from pathlib import Path

import httpx
from google.genai import errors, types
from sqlalchemy import text

from database.factory import engine
from LLM_posts.LLM_requests import BatchSummary, client, serialize

sys.stdout.reconfigure(encoding="utf-8")

HERE = Path(__file__).resolve().parent
PROD = HERE.parent / "LLM_posts"

# ⚠️ ПУТЬ СЫРЬЯ БОЛЬШЕ НЕ ЗАХАРДКОЖЕН. Раньше здесь стоял OUT_DIR = runs_2026-07-28,
# и ЛЮБОЙ повторный запуск затирал window_loss_raw.json — единственное сырьё под
# решением GEMINI_TOKENS_OUTPUT = 9_000. Теперь каталог по умолчанию датируется
# днём запуска, а запись поверх существующего файла требует --force.
MODELS = {
    "lite": "models/gemini-3.1-flash-lite",
    "gemma": "models/gemma-4-31b-it",
}
MODEL = MODELS["lite"]
WINDOWS = [300, 400, 500]
N_CELLS = 6
LO, HI = 350, 600
PAUSE = 13                 # 5 RPM у flash-lite
PAUSE_GEMMA = 20           # упор в TPM (~14.5k входа в минуту), не в RPM
WORST_REPEATS = 2          # повторы самого худшего окна

# ячейки — по одной на автора (как в theme_target_sweep), порядок по id
pick_sql = text("""
    SELECT DISTINCT ON (am.author_id) am.id, am.author_id, u.username,
           am.year_month, am.post_count
    FROM author_month am JOIN users u ON u.id = am.author_id
    WHERE am.post_count BETWEEN :lo AND :hi
    ORDER BY am.author_id, am.id
""")
posts_sql = text("""
    SELECT forum_post_id, text_clean FROM post_tag
    WHERE author_id = :a AND created_at >= :m AND created_at < :m + interval '1 month'
    ORDER BY created_at
""")


def load_cells():
    cells = []
    with engine.connect() as conn:
        rows = sorted(conn.execute(pick_sql, {"lo": LO, "hi": HI}).all(), key=lambda r: r.id)
        for row in rows:
            if len(cells) >= N_CELLS:
                break
            posts = conn.execute(posts_sql, {"a": row.author_id, "m": row.year_month}).all()
            if not posts:
                continue
            cells.append({
                "key": f"{row.username} {row.year_month:%Y-%m}",
                "am_id": row.id,
                "author_id": row.author_id,
                "post_count_db": row.post_count,
                "posts": [{"post_id": p, "text": t or ""} for p, t in posts],
            })
    return cells


class _Resp:
    """Ответ стрима, сложенный обратно в форму обычного ответа.

    Замеру нужны три вещи: текст, usage_metadata и finish_reason. В стриме они
    приходят в последних чанках, поэтому берём последний непустой каждого — сам
    текст при этом склеиваем по всем чанкам.
    """

    def __init__(self, text, usage, candidates):
        self.text = text
        self.usage_metadata = usage
        self.candidates = candidates


def _generate(payload, config):
    """Один запрос. Гемма — только стрим, остальные — обычный вызов."""
    if "gemma" not in MODEL:
        return client.models.generate_content(model=MODEL, contents=payload, config=config)
    parts, usage, candidates = [], None, None
    for chunk in client.models.generate_content_stream(model=MODEL, contents=payload, config=config):
        if chunk.text:
            parts.append(chunk.text)
        if getattr(chunk, "usage_metadata", None):
            usage = chunk.usage_metadata
        if getattr(chunk, "candidates", None):
            candidates = chunk.candidates
    return _Resp("".join(parts), usage, candidates)


def ask_window(posts, prompt):
    """Один запрос ровно как в бою (LLM_requests.compress, ветка не-Гемма).

    Возвращает разбор ЛЮБОГО исхода, включая MAX_TOKENS: обрыв по бюджету — это
    измеряемые данные, а не ошибка, ретраить его нельзя.
    """
    config_kwargs = dict(
        system_instruction=prompt,
        temperature=0,
        response_mime_type="application/json",
        response_schema=BatchSummary,
    )
    # Гемме thinking_config даёт 400, и не-стрим коннект она рвёт на длинной
    # генерации — обе оговорки ровно как в LLM_requests.compress
    if "gemma" not in MODEL:
        config_kwargs["thinking_config"] = types.ThinkingConfig(thinking_budget=0)
    config = types.GenerateContentConfig(**config_kwargs)
    payload = serialize([{"cell_id": 1, "posts": posts}])
    for attempt in range(4):
        try:
            resp = _generate(payload, config)
        except httpx.HTTPError as error:
            print(f"      httpx {type(error).__name__} -> sleep 20")
            time.sleep(20)
            continue
        except errors.APIError as error:
            if getattr(error, "code", None) == 429 and "PerDay" in str(error):
                raise SystemExit("ДНЕВНАЯ КВОТА: останавливаюсь, отчитываюсь тем, что успел")
            print(f"      APIError {getattr(error, 'code', None)} -> sleep 40")
            time.sleep(40)
            continue

        usage = resp.usage_metadata
        finish = resp.candidates[0].finish_reason if resp.candidates else None
        out = {
            "finish_reason": str(finish),
            "tokens_in": getattr(usage, "prompt_token_count", None),
            "tokens_out": getattr(usage, "candidates_token_count", None),
            "raw_len": len(resp.text or ""),
        }
        try:
            parsed = json.loads(resp.text)["cells"][0]
        except (json.JSONDecodeError, KeyError, TypeError, IndexError) as error:
            out.update({"json_ok": False, "json_error": str(error)[:120]})
            return out, None
        out["json_ok"] = True
        return out, parsed
    return {"finish_reason": "НЕТ ОТВЕТА за 4 попытки", "json_ok": False}, None


def measure(posts, prompt, label):
    sent_ids = [p["post_id"] for p in posts]
    sent_set = set(sent_ids)
    stat, parsed = ask_window(posts, prompt)
    stat.update({
        "label": label,
        "sent": len(posts),
        "predicted_out": round(len(posts) * 28.6 + 172),
    })
    if parsed is None:
        stat.update({"got": 0, "lost": len(posts), "lost_pct": 100.0,
                     "invented": 0, "dupes": 0, "n_themes": None})
    else:
        got_posts = parsed.get("posts") or []
        got_ids = []
        for p in got_posts:
            try:
                got_ids.append(int(p["post_id"]))
            except (KeyError, TypeError, ValueError):
                pass
        got_set = set(got_ids)
        lost = len(sent_set - got_set)
        stat.update({
            "got": len(got_posts),
            "got_unique": len(got_set),
            "lost": lost,
            "lost_pct": round(lost * 100 / len(posts), 1),
            "invented": len(got_set - sent_set),
            "dupes": len(got_ids) - len(got_set),
            "n_themes": len(parsed.get("themes") or []),
        })
    ratio = (stat["tokens_out"] / stat["predicted_out"]) if stat.get("tokens_out") else None
    stat["out_vs_formula"] = round(ratio, 2) if ratio else None
    print(f"      {label}: отпр {stat['sent']} верн {stat['got']} потеряно {stat['lost']} "
          f"({stat['lost_pct']}%) выдумано {stat['invented']} дублей {stat['dupes']} "
          f"| {stat['finish_reason']} выход {stat['tokens_out']} против формулы "
          f"{stat['predicted_out']} (x{stat['out_vs_formula']})")
    return stat, parsed


def main():
    global MODEL, PAUSE, WINDOWS, N_CELLS

    today = datetime.date.today().isoformat()
    ap = argparse.ArgumentParser(description="Замер потерь постов при росте окна запроса")
    ap.add_argument("--model", choices=sorted(MODELS), default="lite",
                    help="полоса: lite = flash-lite (по умолчанию), gemma = gemma-4-31b-it")
    ap.add_argument("--windows", default=",".join(str(w) for w in WINDOWS),
                    help=f"размеры окон через запятую (по умолчанию {','.join(str(w) for w in WINDOWS)})")
    ap.add_argument("--cells", type=int, default=N_CELLS, help=f"сколько ячеек взять (по умолчанию {N_CELLS})")
    ap.add_argument("--out", default=None,
                    help=f"куда положить сырьё (по умолчанию experiments/runs_{today}/window_loss_raw.json)")
    ap.add_argument("--force", action="store_true",
                    help="разрешить запись поверх существующего файла сырья")
    args = ap.parse_args()

    MODEL = MODELS[args.model]
    if args.model == "gemma":
        PAUSE = PAUSE_GEMMA
    WINDOWS = [int(w) for w in args.windows.split(",")]
    N_CELLS = args.cells

    raw_path = Path(args.out) if args.out else HERE / f"runs_{today}" / "window_loss_raw.json"
    if raw_path.exists() and not args.force:
        raise SystemExit(
            f"СТОП: {raw_path} уже существует.\n"
            "Прежняя редакция стенда молча затирала сырьё прошлого прогона — так проект\n"
            "уже терял артефакты. Укажи другой --out либо подтверди затирание через --force."
        )

    prompt = (PROD / "prompt.txt").read_text(encoding="utf-8")
    print(f"модель: {MODEL} | пауза {PAUSE}s | окна: {WINDOWS} | ячеек: {N_CELLS}")
    print(f"сырьё будет записано в {raw_path}")
    raw_path.parent.mkdir(parents=True, exist_ok=True)
    cells = load_cells()
    print(f"ячеек: {len(cells)}")
    for c in cells:
        print(f"  {c['key']}: постов в БД {c['post_count_db']}, реально забрано {len(c['posts'])}")

    results = []

    def flush():
        raw_path.write_text(json.dumps(results, ensure_ascii=False, indent=2), encoding="utf-8")

    for cell in cells:
        print(f"\n[cell] {cell['key']} ({len(cell['posts'])} постов)")
        for w in WINDOWS:
            for start in range(0, len(cell["posts"]), w):
                window = cell["posts"][start:start + w]
                label = f"{cell['key']} | окно {w} | часть {start // w + 1}"
                stat, _ = measure(window, prompt, label)
                stat.update({"cell": cell["key"], "window": w, "part": start // w + 1, "repeat": 1})
                results.append(stat)
                flush()
                time.sleep(PAUSE)

    # худшее окно — повторяем, чтобы отличить систематику от одиночного выброса
    scored = [r for r in results if r.get("lost") is not None]
    if scored:
        worst = max(scored, key=lambda r: (r["lost_pct"], r["sent"]))
        print(f"\n[худшее окно] {worst['label']} — потеряно {worst['lost_pct']}%, повторяю {WORST_REPEATS}x")
        cell = next(c for c in cells if c["key"] == worst["cell"])
        start = (worst["part"] - 1) * worst["window"]
        window = cell["posts"][start:start + worst["window"]]
        for rep in range(2, 2 + WORST_REPEATS):
            stat, _ = measure(window, prompt, f"{worst['label']} #{rep}")
            stat.update({"cell": worst["cell"], "window": worst["window"],
                         "part": worst["part"], "repeat": rep})
            results.append(stat)
            flush()
            time.sleep(PAUSE)

    print("\n" + "=" * 110)
    print("{:<34}{:>7}{:>7}{:>7}{:>9}{:>9}{:>7}{:>16}{:>9}{:>9}".format(
        "ячейка", "окно", "часть", "отпр", "верн", "потер%", "выдум", "finish", "выход", "формула"))
    for r in results:
        print("{:<34}{:>7}{:>7}{:>7}{:>9}{:>9}{:>7}{:>16}{:>9}{:>9}".format(
            (r["cell"] + (f" #{r['repeat']}" if r["repeat"] > 1 else ""))[:34],
            r["window"], r["part"], r["sent"], r["got"], r["lost_pct"], r["invented"],
            str(r["finish_reason"]).replace("FinishReason.", "")[:16],
            str(r["tokens_out"]), r["predicted_out"]))
    print(f"\nсырьё: {raw_path}")


if __name__ == "__main__":
    main()
