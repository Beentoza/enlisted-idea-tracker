"""Батч против одиночки: одна тема в запросе или две. Замер на 1000 темах.

ВОПРОС, НА КОТОРЫЙ ОТВЕЧАЕТ СТЕНД
    Решение «батча нет» принято по цене промпта, а не по качеству: без батча
    промпт (800 токенов) платится 22 189 раз и съедает три четверти входа
    корпуса, а прогон перестаёт влезать в суточную квоту (1.54 суток).
    Батч из двух режет это вдвое. Цена вопроса — теряет ли модель темы, когда
    их в запросе две. Стенд меряет ровно это, а не «стало лучше или хуже».

ПОЧЕМУ ОДНИ И ТЕ ЖЕ ТЕМЫ В ОБОИХ РЕЖИМАХ
    Иначе сравнивались бы выборки, а не режимы. Батч отличается ТОЛЬКО
    группировкой: те же 1000 тем, тот же промпт, та же модель, temperature=0.

ЧТО СЧИТАЕТСЯ ПОТЕРЕЙ
    В батче модель обязана вернуть обе темы по их topic_id. Не вернула — тема
    потеряна, и это главное число замера: одиночный режим потерять тему
    физически не может, поэтому у него эта графа всегда ноль.

ЗАПУСК (только с VPS — у Gemma гео-блок, см. память llm-runs-on-vps-only)
    ./venv/bin/python -u experiments/_cut_probe_batch.py --batch 1
    ./venv/bin/python -u experiments/_cut_probe_batch.py --batch 2
    сравнение:  python experiments/_cut_probe_batch.py --score

Выборка везёт тела тем с собой: на VPS posts/topics пустые.
"""
import argparse
import json
import random
import re
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
SAMPLE = HERE / "cut_sample_1000.json"
PROMPT_FILE = ROOT / "architect" / "cut_prompt_en.txt"

# Пары для батча. Фиксированный seed, чтобы прогон повторялся строка в строку.
PAIR_SEED = 20260810

# Минутное окно входных токенов. Пауза считается от фактического веса запроса,
# а не берётся константой: у батча вес другой, и одинаковая пауза сделала бы
# один из режимов медленнее без причины.
TPM = 15_000


def norm(s: str) -> str:
    """Свернуть пробелы, регистр, ё и кавычки. Взято из _cut_probe_2026-08-07:
    модель свободно переставляет кавычки и тире, и сверка по ним заваливает
    честные цитаты."""
    s = (s or "").replace("ё", "е").replace("Ё", "Е").lower()
    s = re.sub(r"[«»\"'`„“”]", "", s)
    s = re.sub(r"[—–−-]", "-", s)
    return re.sub(r"\s+", " ", s).strip()


def user_text(row) -> str:
    return f"ЗАГОЛОВОК: {row['title']}\n\nТЕКСТ:\n{row['body']}"


def batch_text(rows) -> str:
    """Несколько тем в одном запросе. Разделитель тот же, что у serialize()
    в боевом раннере (annotation/LLM_requests.py): модель уже видела эту форму."""
    return "\n\n".join(
        f"===== TOPIC {r['topic_id']} =====\n{user_text(r)}" for r in rows)


def load_prompt(batch: int) -> str:
    """Боевой промпт as is; для батча дописывается ТОЛЬКО абзац про формат.

    Правила нарезки не трогаются ни на букву — иначе замер сравнил бы промпты,
    а не режимы.
    """
    prompt = PROMPT_FILE.read_text(encoding="utf-8")
    if batch == 1:
        return prompt
    return prompt + (
        "\n\nThe input contains several messages, each opening with a line "
        "«===== TOPIC <id> =====». Handle every message separately and return "
        "one entry per message, carrying its id in topic_id. Return an entry "
        "for EVERY message, even when it holds no requests — with an empty "
        "ideas list. Never merge two messages into one entry.\n"
    )


def make_schema(batch: int):
    from pydantic import BaseModel

    class Idea(BaseModel):
        ideya: str
        citata: str

    if batch == 1:
        class Cut(BaseModel):
            ideas: list[Idea]
        return Cut

    class TopicCut(BaseModel):
        topic_id: int
        ideas: list[Idea]

    class CutBatch(BaseModel):
        topics: list[TopicCut]

    return CutBatch


def strip_fence(raw):
    """Gemma заворачивает JSON в markdown-заборчик даже при
    response_mime_type=application/json. Без снятия обёртки json.loads падает,
    и здоровый ответ выглядит как отказ модели."""
    if not raw:
        return raw
    s = raw.strip()
    if s.startswith("```"):
        s = re.sub(r"^```[a-zA-Z]*\s*", "", s)
    return s.rstrip("`").strip()


def parse_answer(raw, batch, sent_ids):
    """JSON -> {topic_id: [ideas]}. Кривой JSON -> None, тема считается битой."""
    s = strip_fence(raw)
    if not s:
        return None
    try:
        d = json.loads(s)
    except json.JSONDecodeError:
        return None
    if not isinstance(d, dict):
        return None

    if batch == 1:
        items = d.get("ideas")
        if items is None:
            return None
        return {sent_ids[0]: items}

    out = {}
    for t in d.get("topics") or []:
        if not isinstance(t, dict):
            continue
        tid = t.get("topic_id")
        # Чужой id — не потеря, а брак: тема, которую мы не посылали, не должна
        # молча занять место присланной.
        if tid in sent_ids and tid not in out:
            out[tid] = t.get("ideas") or []
    return out


# ------------------------------------------------------------------- прогон

def run(rows, batch, model_id, out_path):
    sys.path.insert(0, str(ROOT))
    # Каталог переименован в annotation локально, но на VPS он ещё LLM_posts:
    # переименование не в master, а деплой делает git reset --hard. Берём тот,
    # который есть, — стенду нужен только настроенный под прокси client.
    try:
        from annotation.LLM_requests import client
    except ModuleNotFoundError:
        from LLM_posts.LLM_requests import client
    from google.genai import types, errors
    import constants

    schema = make_schema(batch)
    cfg = types.GenerateContentConfig(
        temperature=0.0,
        system_instruction=load_prompt(batch),
        # Потолок вывода на ВЕСЬ запрос. Тесные 768 из прошлого стенда были
        # страховкой от зацикливания на одной теме; здесь обрезка съела бы
        # вторую тему батча целиком и выглядела бы как потеря.
        max_output_tokens=2048 * batch,
        response_mime_type="application/json",
        response_schema=schema,
        http_options=types.HttpOptions(timeout=constants.CUT_REQUEST_TIMEOUT_MS),
    )

    groups = [rows[i:i + batch] for i in range(0, len(rows), batch)]
    out, t_start = [], time.time()

    for n, group in enumerate(groups, 1):
        sent_ids = [r["topic_id"] for r in group]
        payload = batch_text(group) if batch > 1 else user_text(group[0])
        weight = constants.CUT_PROMPT_TOKENS + len(payload) / constants.CHARS_PER_TOKEN

        raw, err, usage, n429, t0 = None, None, None, 0, time.time()
        for attempt in range(4):
            try:
                r = client.models.generate_content(model=model_id, contents=payload,
                                                   config=cfg)
                raw, err = r.text, None      # СБРОС: иначе ошибка прошлой попытки
                                             # переживёт удачную эту
                usage = getattr(r, "usage_metadata", None)
                if raw is None:
                    fr, parts = None, []
                    if getattr(r, "candidates", None):
                        c = r.candidates[0]
                        fr = getattr(c, "finish_reason", None)
                        parts = [p.text for p in getattr(getattr(c, "content", None),
                                                         "parts", None) or [] if p.text]
                    # При MAX_TOKENS r.text пуст, а куски есть — забираем их,
                    # иначе обрыв не отличить от зацикливания.
                    raw = "".join(parts) or None
                    err = f"empty finish_reason={fr}"
                break
            except errors.ClientError as e:
                if getattr(e, "code", None) == 429:
                    n429 += 1
                    time.sleep(20 * (attempt + 1))
                    continue
                err = f"{type(e).__name__}: {e}"
                break
            except Exception as e:
                err = f"{type(e).__name__}: {e}"
                time.sleep(5)
        else:
            err = "429 не отпустил за 4 попытки"

        sec = round(time.time() - t0, 1)
        out.append({
            "sent_ids": sent_ids,
            "raw_json": raw,
            "err": err,
            "n429": n429,
            "sec": sec,
            "tokens_in": getattr(usage, "prompt_token_count", None),
            "tokens_out": getattr(usage, "candidates_token_count", None),
        })
        got = parse_answer(raw, batch, sent_ids)
        lost = len(sent_ids) - len(got or {})
        print(f"  [{n}/{len(groups)}] {sent_ids} {sec}с"
              f" in={out[-1]['tokens_in']} out={out[-1]['tokens_out']}"
              f"{f' ПОТЕРЯНО {lost}' if lost else ''}"
              f"{f' 429x{n429}' if n429 else ''}"
              f"{' ОШИБКА ' + str(err) if err else ''}", flush=True)

        # Пауза от веса запроса: держим минутное окно, а не фиксированный темп.
        pause = 60.0 * weight / TPM - sec
        if pause > 0:
            time.sleep(pause)

        if n % 50 == 0:                      # промежуточная запись: прогон долгий,
            out_path.write_text(json.dumps(out, ensure_ascii=False),
                                encoding="utf-8")   # обрыв не должен стоить всего

    out_path.write_text(json.dumps(out, ensure_ascii=False), encoding="utf-8")
    print(f"\n{out_path}  запросов {len(out)}  "
          f"за {(time.time() - t_start) / 60:.1f} мин")
    return out


# -------------------------------------------------------------------- разбор

def score(rows, results, batch, label):
    by_id = {r["topic_id"]: r for r in rows}
    sent = lost = broken = n_ideas = n_anchor_bad = 0
    themes_with_ideas = 0
    tin = tout = 0
    secs = []
    gold_cmp = []

    for res in results:
        sent_ids = res["sent_ids"]
        sent += len(sent_ids)
        tin += res.get("tokens_in") or 0
        tout += res.get("tokens_out") or 0
        secs.append(res["sec"])

        got = parse_answer(res.get("raw_json"), batch, sent_ids)
        if got is None:
            broken += len(sent_ids)
            continue
        lost += len(sent_ids) - len(got)

        for tid, ideas in got.items():
            row = by_id[tid]
            hay = norm(f"{row['title']} {row['body']}")
            n_ideas += len(ideas)
            if ideas:
                themes_with_ideas += 1
            for i in ideas:
                if norm(i.get("citata")) not in hay:
                    n_anchor_bad += 1
            if row.get("gold_ideas"):
                gold_cmp.append((tid, len(row["gold_ideas"]), len(ideas)))

    ok = sent - lost - broken
    secs.sort()
    print(f"\n=== {label} ===")
    print(f"  тем отправлено          {sent}")
    print(f"  ПОТЕРЯНО моделью        {lost} ({lost / sent * 100:.1f}%)")
    print(f"  битый/пустой ответ      {broken} ({broken / sent * 100:.1f}%)")
    print(f"  разобрано               {ok}")
    print(f"  идей всего              {n_ideas}, на тему {n_ideas / max(ok, 1):.2f}")
    print(f"  тем без идей            {ok - themes_with_ideas}")
    print(f"  цитата не найдена       {n_anchor_bad} ({n_anchor_bad / max(n_ideas, 1) * 100:.1f}%)")
    print(f"  токенов вход/выход      {tin:,} / {tout:,}   на тему {tin / max(sent, 1):.0f}")
    if secs:
        print(f"  секунд: медиана {secs[len(secs) // 2]:.1f}  p90 {secs[int(len(secs) * .9)]:.1f}"
              f"  max {secs[-1]:.1f}")
    if gold_cmp:
        same = sum(1 for _, g, m in gold_cmp if g == m)
        print(f"  эталонных тем           {len(gold_cmp)}, совпало по числу идей {same}")
        for tid, g, m in gold_cmp:
            mark = "=" if g == m else ("+" if m > g else "-")
            print(f"     {mark} {tid}: эталон {g}, модель {m}")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--batch", type=int, choices=(1, 2), default=1)
    ap.add_argument("--model", default=None)
    ap.add_argument("--limit", type=int, default=0, help="только первые N тем")
    ap.add_argument("--score", action="store_true", help="только посчитать готовые выдачи")
    args = ap.parse_args()

    sys.path.insert(0, str(ROOT))
    import constants
    model_id = args.model or constants.GEMMA_MODEL

    rows = json.loads(SAMPLE.read_text(encoding="utf-8"))
    # Порядок один на оба режима: пары батча — это те же темы, что идут
    # поодиночке, просто склеенные попарно.
    random.Random(PAIR_SEED).shuffle(rows)
    if args.limit:
        rows = rows[:args.limit]

    if args.score:
        for b in (1, 2):
            f = HERE / f"cut_batch_out_b{b}.json"
            if f.exists():
                score(rows, json.loads(f.read_text(encoding="utf-8")), b,
                      f"батч {b}")
        return

    out_path = HERE / f"cut_batch_out_b{args.batch}.json"
    print(f"модель {model_id} | тем {len(rows)} | батч {args.batch} "
          f"| запросов {(len(rows) + args.batch - 1) // args.batch}", flush=True)
    res = run(rows, args.batch, model_id, out_path)
    score(rows, res, args.batch, f"батч {args.batch}")


if __name__ == "__main__":
    main()
