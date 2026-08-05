"""Замер reduce-прохода: темы и сводка ЯЧЕЙКИ из тем и сводок её ОКОН.

Зачем. При окне 300 постов 681 ячейка (42.4% корпуса) режется на 2-10 окон.
Окно — не ячейка: темы окон не суммируются в темы месяца, сводки окон — не сводка
месяца. Решение (`_runs_2026-07-30.md` §5) — отдельный reduce-проход на Гемме.
Промпт под него — `LLM_posts/prompt_reduce.txt`, боевой `prompt.txt` не трогается.

Стенд гоняется в четыре фазы, каждая пишет своё сырьё и переживает перезапуск:

    plan    — SELECT-ы, НОЛЬ запросов к модели. Отбирает ячейки, режет на окна
              по боевому правилу (равные окна, n = ceil(pc/300)), кладёт посты.
    leaf    — боевой prompt.txt по каждому окну на flash-lite: так окна выглядят
              в бою. Это единственная дорогая фаза.
    reduce  — prompt_reduce.txt по темам/сводкам окон каждой ячейки. Гемма и
              flash-lite отдельными прогонами.
    score   — метрики, НОЛЬ запросов. Поячеечная таблица, не агрегат.

    .venv/Scripts/python.exe -u -m experiments.reduce_probe plan
    .venv/Scripts/python.exe -u -m experiments.reduce_probe leaf
    .venv/Scripts/python.exe -u -m experiments.reduce_probe reduce --model gemma
    .venv/Scripts/python.exe -u -m experiments.reduce_probe reduce --model lite
    .venv/Scripts/python.exe -u -m experiments.reduce_probe score

БД: ТОЛЬКО SELECT. Ячейки берутся детерминированно, никакого random().
Сырьё не затирается без --force: проект уже терял артефакты молчаливой перезаписью.
"""
import argparse
import datetime
import json
import re
import sys
import time
from pathlib import Path

import httpx
from google.genai import errors, types
from pydantic import BaseModel, Field
from sqlalchemy import text

from database.factory import engine
from LLM_posts.LLM_requests import BatchSummary, client, serialize
from experiments import prompt_metrics as pm

sys.stdout.reconfigure(encoding="utf-8")

HERE = Path(__file__).resolve().parent
PROD = HERE.parent / "LLM_posts"

MODELS = {
    "lite": "models/gemini-3.1-flash-lite",
    "gemma": "models/gemma-4-31b-it",
}
PAUSE = {"lite": 13, "gemma": 20}   # lite: 5 RPM. gemma: упор в TPM, не в RPM
WINDOW = 300                        # боевое окно (_run_2026-07-31.md §2)

# Раскладка выборки по числу окон. Корпус: 530 ячеек по 2 окна, 109 по 3, 32 по 4,
# 7 по 5, по одной на 6, 8 и 10. Берём хвост целиком — он и есть худший случай,
# ради которого reduce существует, — и добираем медиану двухоконными.
STRATA = {2: 5, 3: 3, 4: 2, 5: 1, 6: 1, 8: 1, 10: 1}   # 14 ячеек
# страты 5/6/8/10 берутся целиком: в корпусе их 7/1/1/1, выбирать не из чего.
# Ниже этой границы один автор в выборку дважды не попадает.
RARE = 5

pick_sql = text("""
    SELECT DISTINCT ON (am.author_id)
           am.id, am.author_id, u.username, am.year_month, am.post_count
    FROM author_month am JOIN users u ON u.id = am.author_id
    WHERE am.post_count > :w
      AND ceil(am.post_count / cast(:w AS numeric)) = :n
    ORDER BY am.author_id, am.id
""")
posts_sql = text("""
    SELECT forum_post_id, text_clean FROM post_tag
    WHERE author_id = :a AND created_at >= :m AND created_at < :m + interval '1 month'
    ORDER BY created_at, forum_post_id
""")


# ------------------------------------------------------------------ схема reduce

class ReduceTheme(BaseModel):
    id: int
    name: str
    # ключи окон, попавшие в эту тему: ["W1T3", "W3T1"].
    # Без них reduce нечем измерить (что потеряно, что слито) и, главное,
    # нечем разрешить post_tag.theme: он ЛОКАЛЕН для окна, и без карты
    # «тема окна -> тема месяца» теги тем в 42.4% корпуса — мусор
    # (`_run_2026-07-31.md` §3.7).
    sources: list[str]


class ReduceCell(BaseModel):
    cell_id: int
    themes: list[ReduceTheme] = Field(max_length=8)
    summary: str


class ReduceBatch(BaseModel):
    cells: list[ReduceCell]


def theme_key(window_no: int, theme_id: int) -> str:
    return f"W{window_no}T{theme_id}"


def serialize_reduce(cells) -> str:
    """cells -> текст запроса reduce.

    Маркер ячейки байт-в-байт как в боевом `serialize`: по нему модель находит
    границы блоков, и промпт называет его тем же текстом.
    """
    lines = []
    for cell in cells:
        lines.append(f"===== CELL {cell['cell_id']} =====")
        lines.append(f"POSTS {cell['post_count']} WINDOWS {len(cell['windows'])}")
        for w in cell["windows"]:
            lines.append(f"--- WINDOW {w['window_no']} ({w['post_count']} posts) ---")
            lines.append("THEMES")
            if w["themes"]:
                for t in w["themes"]:
                    lines.append(f"[{theme_key(w['window_no'], t['id'])}] {t['name']}")
            else:
                lines.append("(none)")
            lines.append("SUMMARY")
            lines.append(" ".join((w["summary"] or "").split()) or "(none)")
    return "\n".join(lines)


# ------------------------------------------------------------------ запрос

class _Resp:
    def __init__(self, text, usage, candidates):
        self.text, self.usage_metadata, self.candidates = text, usage, candidates


def ask(payload, prompt, schema, model_key):
    """Один запрос, ровно как в бою (`LLM_requests.compress`).

    Гемма: стрим обязателен, `thinking_config` даёт 400 — обе оговорки скопированы,
    а не изобретены заново.
    """
    model = MODELS[model_key]
    config_kwargs = dict(
        system_instruction=prompt,
        temperature=0,
        response_mime_type="application/json",
        response_schema=schema,
    )
    if model_key != "gemma":
        config_kwargs["thinking_config"] = types.ThinkingConfig(thinking_budget=0)
    config = types.GenerateContentConfig(**config_kwargs)

    for _ in range(4):
        try:
            if model_key == "gemma":
                parts, usage, candidates = [], None, None
                for chunk in client.models.generate_content_stream(
                        model=model, contents=payload, config=config):
                    if chunk.text:
                        parts.append(chunk.text)
                    if getattr(chunk, "usage_metadata", None):
                        usage = chunk.usage_metadata
                    if getattr(chunk, "candidates", None):
                        candidates = chunk.candidates
                resp = _Resp("".join(parts), usage, candidates)
            else:
                resp = client.models.generate_content(model=model, contents=payload, config=config)
        except httpx.HTTPError as error:
            print(f"      httpx {type(error).__name__} -> sleep 20")
            time.sleep(20)
            continue
        except errors.APIError as error:
            if getattr(error, "code", None) == 429 and "PerDay" in str(error):
                raise SystemExit("ДНЕВНАЯ КВОТА: останавливаюсь, сырьё на диске")
            # гео-блок: прокси отвалился. Ретраить нельзя — прожжём очередь
            # запросов впустую и всё равно получим 400 (`infra/proxy.md` §8)
            if getattr(error, "code", None) == 400 and "FAILED_PRECONDITION" in str(error):
                raise SystemExit(
                    "400 FAILED_PRECONDITION — гео-блок. Прокси не поднят.\n"
                    "Проверить: mihomo на 127.0.0.1:7891 жив и LLM_PROXY есть в .env.")
            print(f"      APIError {getattr(error, 'code', None)} -> sleep 40")
            time.sleep(40)
            continue

        usage = resp.usage_metadata
        finish = resp.candidates[0].finish_reason if resp.candidates else None
        meta = {
            "finish_reason": str(finish),
            "tokens_in": getattr(usage, "prompt_token_count", None),
            "tokens_out": getattr(usage, "candidates_token_count", None),
        }
        try:
            parsed = json.loads(resp.text)["cells"][0]
        except (json.JSONDecodeError, KeyError, TypeError, IndexError) as error:
            # у Геммы битый JSON приходит и при finish_reason=STOP — это
            # измеряемый отказ, а не повод ретраить (`limits.md` §5)
            meta.update({"json_ok": False, "json_error": str(error)[:120]})
            return meta, None
        meta["json_ok"] = True
        return meta, parsed
    return {"finish_reason": "НЕТ ОТВЕТА за 4 попытки", "json_ok": False}, None


# ------------------------------------------------------------------ фазы

def out_dir(args):
    d = HERE / f"runs_{args.date}"
    d.mkdir(parents=True, exist_ok=True)
    return d


def guard(path, force):
    if path.exists() and not force:
        raise SystemExit(f"СТОП: {path} уже существует. Другой --date либо --force.")


def phase_plan(args):
    """Отбор ячеек и нарезка на окна. Ноль запросов к модели."""
    path = out_dir(args) / "reduce_plan.json"
    guard(path, args.force)

    cells = []
    seen_authors = set()
    with engine.connect() as conn:
        # страты идут от редкой к частой: у 8- и 10-оконной ровно по одной ячейке
        # в корпусе, выбора там нет. Двухоконные добираются авторами, которых ещё
        # не взяли, — иначе один говорун занимает четверть выборки.
        for n_windows, want in sorted(STRATA.items(), reverse=True):
            rows = conn.execute(pick_sql, {"w": WINDOW, "n": n_windows}).all()
            rows = [r for r in sorted(rows, key=lambda r: r.id)
                    if n_windows >= RARE or r.author_id not in seen_authors][:want]
            for row in rows:
                seen_authors.add(row.author_id)
                posts = conn.execute(posts_sql, {"a": row.author_id, "m": row.year_month}).all()
                posts = [{"post_id": p, "text": t or ""} for p, t in posts]
                if not posts:
                    continue
                # боевое правило: окна РАВНЫЕ, n = ceil(pc/300), размер ceil(pc/n)
                n = -(-len(posts) // WINDOW)
                size = -(-len(posts) // n)
                windows = [
                    {"window_no": i + 1, "posts": posts[i * size:(i + 1) * size]}
                    for i in range(n)
                ]
                cells.append({
                    "cell_id": row.id,
                    "key": f"{row.username} {row.year_month:%Y-%m}",
                    "author_id": row.author_id,
                    "post_count": len(posts),
                    "post_count_db": row.post_count,
                    "n_windows": n,
                    "windows": [
                        {"window_no": w["window_no"], "post_count": len(w["posts"]),
                         "posts": w["posts"]} for w in windows
                    ],
                })

    path.write_text(json.dumps(cells, ensure_ascii=False, indent=2), encoding="utf-8")
    total_w = sum(c["n_windows"] for c in cells)
    print(f"{'ячейка':<36}{'постов':>8}{'окон':>6}  размеры окон")
    for c in cells:
        sizes = ",".join(str(w["post_count"]) for w in c["windows"])
        print(f"{c['key'][:36]:<36}{c['post_count']:>8}{c['n_windows']:>6}  {sizes}")
    print(f"\nячеек {len(cells)}, окон {total_w}")
    print(f"ЦЕНА фазы leaf: {total_w} запросов flash-lite "
          f"({total_w * 100 / 500:.1f}% её RPD), ~{total_w * (PAUSE['lite'] + 20) / 60:.0f} мин стены")
    print(f"ЦЕНА фазы reduce: {len(cells)} запросов на модель "
          f"(Гемма {len(cells) * 100 / 14400:.2f}% RPD, lite {len(cells) * 100 / 500:.1f}% RPD)")
    print(f"сырьё: {path}")


def phase_leaf(args):
    """Боевой промпт по каждому окну. Единственная дорогая фаза."""
    plan = json.loads((out_dir(args) / "reduce_plan.json").read_text(encoding="utf-8"))
    path = out_dir(args) / "reduce_leaf.json"
    done = {}
    if path.exists():
        done = {f"{d['cell_id']}:{d['window_no']}": d
                for d in json.loads(path.read_text(encoding="utf-8"))}
        print(f"продолжаю: уже готово {len(done)} окон")

    prompt = (PROD / "prompt.txt").read_text(encoding="utf-8")
    results = list(done.values())

    def flush():
        path.write_text(json.dumps(results, ensure_ascii=False, indent=2), encoding="utf-8")

    for cell in plan:
        for w in cell["windows"]:
            tag = f"{cell['cell_id']}:{w['window_no']}"
            if tag in done:
                continue
            print(f"[leaf] {cell['key']} окно {w['window_no']}/{cell['n_windows']} "
                  f"({w['post_count']} постов)")
            payload = serialize([{"cell_id": cell["cell_id"], "posts": w["posts"]}])
            meta, parsed = ask(payload, prompt, BatchSummary, "lite")
            rec = {"cell_id": cell["cell_id"], "key": cell["key"],
                   "window_no": w["window_no"], "post_count": w["post_count"], **meta}
            if parsed:
                sent = {p["post_id"] for p in w["posts"]}
                got = [p for p in (parsed.get("posts") or []) if p.get("post_id") in sent]
                rec.update({
                    "themes": parsed.get("themes") or [],
                    "summary": parsed.get("summary", ""),
                    "n_returned": len(got),
                    "lost": len(sent - {p["post_id"] for p in got}),
                })
            else:
                rec.update({"themes": [], "summary": "", "n_returned": 0, "lost": w["post_count"]})
            print(f"      тем {len(rec['themes'])}, потеряно постов {rec['lost']}, "
                  f"{rec['finish_reason']}")
            results.append(rec)
            flush()
            time.sleep(PAUSE["lite"])
    print(f"сырьё: {path}")


def phase_reduce(args):
    """Reduce по каждой ячейке. K=1: вход крошечный, паковать нечего."""
    plan = {c["cell_id"]: c for c in
            json.loads((out_dir(args) / "reduce_plan.json").read_text(encoding="utf-8"))}
    leaf = json.loads((out_dir(args) / "reduce_leaf.json").read_text(encoding="utf-8"))
    by_cell = {}
    for rec in leaf:
        by_cell.setdefault(rec["cell_id"], []).append(rec)

    path = out_dir(args) / f"reduce_out_{args.model}.json"
    done = {}
    if path.exists():
        done = {d["cell_id"]: d for d in json.loads(path.read_text(encoding="utf-8"))}
        print(f"продолжаю: уже готово {len(done)} ячеек")

    # prompt_reduce переехал в LLM_posts/_archive: боевого прохода по нему ещё
    # нет, рядом с рабочим кодом ему не место, а стенду он нужен.
    prompt = (PROD / "_archive" / "prompt_reduce.txt").read_text(encoding="utf-8")
    results = list(done.values())

    def flush():
        path.write_text(json.dumps(results, ensure_ascii=False, indent=2), encoding="utf-8")

    for cell_id, cell in plan.items():
        if cell_id in done:
            continue
        wins = sorted(by_cell.get(cell_id, []), key=lambda r: r["window_no"])
        if len(wins) != cell["n_windows"]:
            print(f"[skip] {cell['key']}: окон {len(wins)} из {cell['n_windows']}")
            continue
        payload = serialize_reduce([{
            "cell_id": cell_id, "post_count": cell["post_count"],
            "windows": [{"window_no": w["window_no"], "post_count": w["post_count"],
                         "themes": w["themes"], "summary": w["summary"]} for w in wins],
        }])
        print(f"[reduce {args.model}] {cell['key']} — окон {len(wins)}, "
              f"тем на входе {sum(len(w['themes']) for w in wins)}")
        meta, parsed = ask(payload, prompt, ReduceBatch, args.model)
        rec = {"cell_id": cell_id, "key": cell["key"], "model": args.model,
               "payload_chars": len(payload), **meta}
        rec["themes"] = (parsed or {}).get("themes") or []
        rec["summary"] = (parsed or {}).get("summary", "")
        print(f"      тем на выходе {len(rec['themes'])}, {rec['finish_reason']}, "
              f"вход {rec['tokens_in']} выход {rec['tokens_out']}")
        results.append(rec)
        flush()
        time.sleep(PAUSE[args.model])
    print(f"сырьё: {path}")


# ------------------------------------------------------------------ метрики

def covered_by_name(win_name: str, out_names: list[str]) -> bool:
    """Тема окна «попала в выход хоть в каком-то виде» — по общей КОНКРЕТНОЙ основе.

    Механическая линейка потери: если ни одно имя на выходе не делит с именем окна
    ни одного неродового слова (основа 5 символов), тема исчезла бесследно.
    Ловит не всё (синонимы разойдутся), поэтому в отчёт идёт вместе с ручной
    проверкой, а не вместо неё.
    """
    stems = {w[:5] for w in pm.content_words(win_name) if not pm.is_generic_word(w)}
    if not stems:
        return True   # родовое имя окна и не должно доезжать: терять нечего
    for name in out_names:
        other = {w[:5] for w in pm.content_words(name) if not pm.is_generic_word(w)}
        if stems & other:
            return True
    return False


def score_cell(cell, wins, out):
    keys = {theme_key(w["window_no"], t["id"]): t["name"]
            for w in wins for t in w["themes"]}
    out_themes = out.get("themes") or []
    out_names = [t.get("name", "") for t in out_themes]

    used, bad_keys, dupes = [], [], []
    for t in out_themes:
        for k in t.get("sources") or []:
            if k not in keys:
                bad_keys.append(k)
            elif k in used:
                dupes.append(k)
            else:
                used.append(k)
    unused = [k for k in keys if k not in used]

    body = " ".join(p["text"] for w in cell["windows"] for p in w["posts"])
    lo, hi = pm.theme_band(cell["post_count"])
    merged = [t for t in out_themes if len({k[:k.index("T")] for k in (t.get("sources") or [])}) > 1
              or len(t.get("sources") or []) > 1]
    win_freq = [len({k[:k.index("T")] for k in (t.get("sources") or []) if "T" in k})
                for t in out_themes]

    return {
        "key": cell["key"],
        "cell_id": cell["cell_id"],
        "posts": cell["post_count"],
        "windows": cell["n_windows"],
        "themes_in": len(keys),
        "themes_out": len(out_themes),
        "band": (lo, hi),
        "band_ok": lo <= len(out_themes) <= hi,
        "lost_keys": unused,
        "lost": len(unused),
        # потеряна БЕССЛЕДНО: ключ не в sources И ни одно имя выхода не делит с ней основу
        "lost_hard": sum(1 for k in unused if not covered_by_name(keys[k], out_names)),
        "merged_groups": [{"name": t.get("name"), "sources": t.get("sources"),
                           "from": [keys[k] for k in (t.get("sources") or []) if k in keys]}
                          for t in merged],
        "n_merged": len(merged),
        "bad_keys": bad_keys,
        "dup_keys": dupes,
        "empty_sources": sum(1 for t in out_themes if not (t.get("sources") or [])),
        "n_generic": sum(1 for n in out_names if pm.is_generic_name(n)),
        "n_unanchored": sum(1 for n in out_names if not pm.anchored(n, body)),
        "verbatim": sum(1 for t in out_themes
                        if t.get("name") in [keys[k] for k in (t.get("sources") or []) if k in keys]),
        "order_ok": win_freq == sorted(win_freq, reverse=True),
        "summary_flags": pm.summary_flags(out.get("summary", "")),
        "summary_window_word": bool(re.search(r"\bокн\w+|\bчаст[ьи]\s+месяца", pm._norm(out.get("summary", "")))),
        "names": out_names,
        "summary": out.get("summary", ""),
        # база сравнения: имена ОКОН по той же линейке
        "in_generic": sum(1 for n in keys.values() if pm.is_generic_name(n)),
        "in_unanchored": sum(1 for n in keys.values() if not pm.anchored(n, body)),
    }


def phase_score(args):
    d = out_dir(args)
    plan = {c["cell_id"]: c for c in json.loads((d / "reduce_plan.json").read_text(encoding="utf-8"))}
    leaf = json.loads((d / "reduce_leaf.json").read_text(encoding="utf-8"))
    by_cell = {}
    for rec in leaf:
        by_cell.setdefault(rec["cell_id"], []).append(rec)

    report = {}
    for model_key in ("gemma", "lite"):
        path = d / f"reduce_out_{model_key}.json"
        if not path.exists():
            continue
        rows = []
        for out in json.loads(path.read_text(encoding="utf-8")):
            cell = plan[out["cell_id"]]
            wins = sorted(by_cell[out["cell_id"]], key=lambda r: r["window_no"])
            rows.append(score_cell(cell, wins, out))
        report[model_key] = rows

        print(f"\n===== {model_key} =====")
        head = ("ячейка", "пост", "ок", "вх", "вых", "потер", "безсл", "слито", "gen", "unanch", "полоса")
        print("{:<30}{:>6}{:>4}{:>5}{:>5}{:>7}{:>7}{:>7}{:>5}{:>7}{:>8}".format(*head))
        for r in rows:
            print("{:<30}{:>6}{:>4}{:>5}{:>5}{:>7}{:>7}{:>7}{:>5}{:>7}{:>8}".format(
                r["key"][:30], r["posts"], r["windows"], r["themes_in"], r["themes_out"],
                r["lost"], r["lost_hard"], r["n_merged"], r["n_generic"], r["n_unanchored"],
                "да" if r["band_ok"] else "НЕТ"))
        n = len(rows)
        print(f"  тем на входе {sum(r['themes_in'] for r in rows)}, на выходе "
              f"{sum(r['themes_out'] for r in rows)}, потеряно "
              f"{sum(r['lost'] for r in rows)} (бесследно {sum(r['lost_hard'] for r in rows)})")
        print(f"  generic на выходе {sum(r['n_generic'] for r in rows)} против "
              f"{sum(r['in_generic'] for r in rows)} у окон; unanchored "
              f"{sum(r['n_unanchored'] for r in rows)} против {sum(r['in_unanchored'] for r in rows)}")
        print(f"  в полосе {sum(1 for r in rows if r['band_ok'])}/{n}; "
              f"имя взято у окна дословно {sum(r['verbatim'] for r in rows)}/"
              f"{sum(r['themes_out'] for r in rows)}; порядок по частоте "
              f"{sum(1 for r in rows if r['order_ok'])}/{n}")
        print(f"  битых ключей {sum(len(r['bad_keys']) for r in rows)}, дублей "
              f"{sum(len(r['dup_keys']) for r in rows)}, пустых sources "
              f"{sum(r['empty_sources'] for r in rows)}")
        print(f"  сводок с флагами {sum(1 for r in rows if r['summary_flags'])}, "
              f"со словом «окно» {sum(1 for r in rows if r['summary_window_word'])}")

    (d / "reduce_score.json").write_text(json.dumps(report, ensure_ascii=False, indent=2),
                                         encoding="utf-8")
    # склейки — глазами: механической линейки под ложную склейку нет и не будет
    hand = d / "reduce_merges_для_рук.txt"
    with hand.open("w", encoding="utf-8") as f:
        for model_key, rows in report.items():
            f.write(f"===== {model_key} =====\n")
            for r in rows:
                if not r["merged_groups"]:
                    continue
                f.write(f"\n--- {r['key']} ---\n")
                for g in r["merged_groups"]:
                    f.write(f"  ВЫХОД: {g['name']}\n")
                    for src in g["from"]:
                        f.write(f"    <- {src}\n")
                    f.write("    вердикт (склейка верна / ЛОЖНАЯ): \n")
    print(f"\nсырьё: {d / 'reduce_score.json'}\nсклейки на руки: {hand}")


def main():
    today = datetime.date.today().isoformat()
    ap = argparse.ArgumentParser(description="Замер reduce-прохода")
    ap.add_argument("phase", choices=["plan", "leaf", "reduce", "score"])
    ap.add_argument("--model", choices=sorted(MODELS), default="gemma")
    ap.add_argument("--date", default=today, help="каталог runs_<date>")
    ap.add_argument("--force", action="store_true", help="разрешить перезапись сырья фазы plan")
    args = ap.parse_args()
    {"plan": phase_plan, "leaf": phase_leaf,
     "reduce": phase_reduce, "score": phase_score}[args.phase](args)


if __name__ == "__main__":
    main()
