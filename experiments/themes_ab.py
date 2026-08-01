"""A/B по именам тем: боевой промпт против якорного варианта.

    python -m experiments.themes_ab --parts 205 9034
    python -m experiments.themes_ab                      # набор по умолчанию
    python -m experiments.themes_ab --arms anchor        # только одна рука

ЧТО ПРОВЕРЯЕТСЯ
    Замер 01.08 на смоуке: саммари выходит конкретным ("перенос винтовки Тип Хей
    на 4 БР"), а имена тем — родовыми ("японское вооружение в игре"), и пять из
    восьми имён нарушают правила, перечисленные в самом prompt.txt. Обе модели
    одинаково, значит дело не в модели.
    Рука anchor меняет три вещи разом (см. _build_prompt_anchor.py): порядок
    вывода summary -> themes, обязательную цитату-якорь у каждой темы и правило
    ANCHORED вместо оценочного SPECIFIC. Это ОДНА гипотеза «специфика у модели
    есть, но не доходит до структурного поля», а не три независимых правки;
    разбирать их по одной есть смысл только если рука выиграет.

ЧЕГО СКРИПТ НЕ ДЕЛАЕТ
    Не пишет в БД вообще ничего: части не застолбляются, теги не сохраняются.
    Посты читаются по part_id тем же порядком, что в бою (created_at,
    forum_post_id). Боевой prompt.txt не трогается — якорный лежит в experiments.

МЕТРИКИ
    родовые   — prompt_metrics.is_generic_name: в имени нет ни одного
                конкретного слова, либо склейка через "и" из пустых половин;
    якорные   — prompt_metrics.anchored: хотя бы одно конкретное слово имени
                буквально встречается в постах ячейки;
    столкн.   — одно и то же имя выдано РАЗНЫМ авторам. Это и есть продуктовый
                отказ: имя, которое подходит двоим, не описывает никого.
                На выборке в несколько ячеек метрика слабая — смотреть как
                сигнал, а не как оценку.
"""
import argparse
import json
import re
import sys
import time
from collections import Counter, defaultdict
from pathlib import Path

import httpx
from google.genai import errors, types
from pydantic import BaseModel, Field
from sqlalchemy import text

from LLM_posts.LLM_requests import BatchSummary, PostTone, client, serialize
from database.uow import UnitOfWork
from experiments import prompt_metrics as M

HERE = Path(__file__).resolve().parent
PROD = HERE.parent / "LLM_posts"

FLASH = "models/gemini-3.1-flash-lite"
GEMMA = "models/gemma-4-31b-it"

# Части смоука + добор для метрики столкновений: одна ячейка = один автор,
# а на двух авторах столкновение имён не измеряется в принципе.
DEFAULT_PARTS = [205, 9034]

PAUSE_FLASH = 13     # RPD не жмёт (500/сут), держим дистанцию по RPM
PAUSE_GEMMA = 25     # упор в TPM ~14.5k входа в минуту


# --------------------------------------------------------------------------
# схема якорной руки: summary раньше themes, у темы есть цитата
# --------------------------------------------------------------------------
# Порядок полей = порядок генерации, поэтому схему нельзя переиспользовать от
# боевой: перестановка в тексте промпта без перестановки в схеме дала бы модели
# две противоречащие инструкции, и рука мерила бы конфликт, а не правку.

class ThemeItemAnchored(BaseModel):
    id: int
    anchor: str                            # цитата пишется ПЕРЕД именем
    name: str


class CellAnchored(BaseModel):
    cell_id: int
    summary: str
    themes: list[ThemeItemAnchored] = Field(max_length=8)
    posts: list[PostTone]


class BatchSummaryAnchored(BaseModel):
    cells: list[CellAnchored]


ARMS = {
    "base":   (PROD / "prompt.txt",       BatchSummary),
    "anchor": (HERE / "prompt_anchor.txt", BatchSummaryAnchored),
}


# --------------------------------------------------------------------------

def load_parts(part_ids):
    """Части из БД: посты в боевом порядке. Только SELECT."""
    cells = []
    with UnitOfWork() as uow:
        for pid in part_ids:
            meta = uow.session.execute(text("""
                SELECT ap.id, ap.post_count, ap.tokens_input, am.author_id, am.year_month,
                       EXISTS (SELECT 1 FROM author_part s
                               WHERE s.author_month_id = ap.author_month_id
                                 AND (s.tokens_output > 6000 OR s.tokens_input > 13000)) AS flash
                FROM author_part ap JOIN author_month am ON am.id = ap.author_month_id
                WHERE ap.id = :i"""), {"i": pid}).one()
            posts = uow.session.execute(text("""
                SELECT forum_post_id, text_clean FROM post_tag
                WHERE part_id = :i ORDER BY created_at, forum_post_id"""), {"i": pid}).all()
            cells.append({
                "cell_id": meta.id,
                "author": meta.author_id,
                "month": str(meta.year_month),
                "model": FLASH if meta.flash else GEMMA,
                "posts": [{"post_id": p.forum_post_id, "text": p.text_clean or ""}
                          for p in posts],
            })
    return cells


def ask(cell, prompt, schema, model):
    """Один запрос по одной ячейке. Ретраи ограничены — 429 не должен крутиться вечно."""
    kwargs = dict(system_instruction=prompt, temperature=0,
                  response_mime_type="application/json", response_schema=schema)
    if "gemma" not in model:
        kwargs["thinking_config"] = types.ThinkingConfig(thinking_budget=0)
    config = types.GenerateContentConfig(**kwargs)
    payload = [{"cell_id": cell["cell_id"], "posts": cell["posts"]}]

    for attempt in range(1, 7):
        try:
            if "gemma" in model:
                chunks = [c.text for c in client.models.generate_content_stream(
                    model=model, contents=serialize(payload), config=config) if c.text]
                raw = "".join(chunks)
            else:
                raw = client.models.generate_content(
                    model=model, contents=serialize(payload), config=config).text
            return json.loads(raw)["cells"][0]
        except httpx.HTTPError as e:
            print(f"      httpx {type(e).__name__}, попытка {attempt}/6 -> 20 с"); time.sleep(20)
        except errors.APIError as e:
            print(f"      APIError {getattr(e, 'code', None)}, попытка {attempt}/6 -> 40 с"); time.sleep(40)
        except (json.JSONDecodeError, KeyError, TypeError, IndexError) as e:
            print(f"      плохой JSON ({e}), попытка {attempt}/6 -> 10 с"); time.sleep(10)
    return None


def score(cell, answer):
    """Метрики по одной ячейке. Возвращает None, если ответа нет."""
    if answer is None:
        return None
    body = " ".join(p["text"] for p in cell["posts"])
    themes = answer.get("themes") or []
    names = [t.get("name", "") for t in themes]
    tones = Counter(p.get("tone") for p in (answer.get("posts") or []))
    return {
        "cell_id": cell["cell_id"], "author": cell["author"], "month": cell["month"],
        "n_posts": len(cell["posts"]), "returned": len(answer.get("posts") or []),
        "n_themes": len(themes),
        "names": names,
        "anchors": [t.get("anchor") for t in themes if t.get("anchor")],
        "generic": [n for n in names if M.is_generic_name(n)],
        "unanchored": [n for n in names if not M.anchored(n, body)],
        "summary": answer.get("summary", ""),
        "summary_flags": M.summary_flags(answer.get("summary", "")),
        "tones": dict(tones),
        "non_neutral": sum(v for k, v in tones.items() if k != "neutral"),
        "mock_dev": tones.get("mock_dev", 0),
    }


def collisions(scores):
    """Имена, доставшиеся РАЗНЫМ авторам."""
    owners = defaultdict(set)
    for s in scores:
        for n in s["names"]:
            owners[re.sub(r"\s+", " ", n.strip().lower())].add(s["author"])
    return {n: sorted(a) for n, a in owners.items() if len(a) > 1}


def report(results):
    print("\n" + "=" * 78)
    for arm, scores in results.items():
        good = [s for s in scores if s]
        if not good:
            print(f"\n### {arm}: ни одного ответа"); continue
        names = sum(len(s["names"]) for s in good)
        gen = sum(len(s["generic"]) for s in good)
        unanch = sum(len(s["unanchored"]) for s in good)
        coll = collisions(good)
        print(f"\n### {arm}   ячеек {len(good)}, тем {names}")
        print(f"  родовых имён      {gen:>3} / {names}  ({gen / names * 100:.0f}%)")
        print(f"  неякорных имён    {unanch:>3} / {names}  ({unanch / names * 100:.0f}%)")
        print(f"  столкновений имён {len(coll):>3}")
        print(f"  не-neutral        {sum(s['non_neutral'] for s in good):>3} "
              f"из {sum(s['returned'] for s in good)} постов, "
              f"mock_dev {sum(s['mock_dev'] for s in good)}")
        print(f"  претензий к summary {sum(len(s['summary_flags']) for s in good)}")
        for s in good:
            print(f"\n  -- часть {s['cell_id']} (автор {s['author']}, {s['month']}, "
                  f"{s['n_posts']} постов, вернулось {s['returned']})")
            for n in s["names"]:
                mark = "родовое" if n in s["generic"] else ("неякорн" if n in s["unanchored"] else "ok")
                print(f"     [{mark:>7}] {n}")
            for a in s["anchors"]:
                print(f"       якорь: «{a}»")
            print(f"     summary: {s['summary'][:200]}")


def main():
    ap = argparse.ArgumentParser(description="A/B имён тем")
    ap.add_argument("--parts", nargs="+", type=int, default=DEFAULT_PARTS)
    ap.add_argument("--arms", nargs="+", choices=list(ARMS), default=list(ARMS))
    ap.add_argument("--out", default=None)
    args = ap.parse_args()

    cells = load_parts(args.parts)
    print(f"ячеек {len(cells)}: " + ", ".join(
        f"{c['cell_id']}({len(c['posts'])} постов, {'flash' if c['model'] == FLASH else 'gemma'})"
        for c in cells))

    results = {}
    for arm in args.arms:
        path, schema = ARMS[arm]
        prompt = path.read_text(encoding="utf-8")
        print(f"\n=== рука {arm} ({path.name}, {len(prompt)} символов) ===")
        scores = []
        for cell in cells:
            print(f"  часть {cell['cell_id']} -> {cell['model']}")
            answer = ask(cell, prompt, schema, cell["model"])
            scores.append(score(cell, answer))
            if answer is None:
                print("      ОТВЕТА НЕТ")
            time.sleep(PAUSE_GEMMA if "gemma" in cell["model"] else PAUSE_FLASH)
        results[arm] = scores

    report(results)
    out = Path(args.out) if args.out else HERE / "themes_ab_result.json"
    out.write_text(json.dumps(results, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"\nсырьё: {out}")


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    main()
