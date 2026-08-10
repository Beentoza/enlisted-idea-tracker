"""Замер НАРЕЗКИ предложений на идеи (шаг 6): локальная модель против Gemma.

ВОПРОС
    Кирилл спросил, насколько хуже справится локалка на RTX 4060 (8 ГБ) — там
    потолок 4B в 4-bit, Gemma-27B туда не влезает физически.

ЧТО МЕРЯЕМ, И ПОЧЕМУ ИМЕННО ЭТО
    Не «качество формулировок» — его не с чем сравнить объективно. Меряем ЧИСЛО
    ИДЕЙ НА ТЕМУ против ручной нарезки, потому что у ошибки нарезки два
    направления и они НЕ равны по вреду:

      недорез (1 идея на тему) — это примерно тело темы. BM25 по сырым телам уже
        работает (full_map.tsv построен именно так), то есть недорез деградирует
        к текущему baseline и ничего не теряет;
      перерез — рвёт тему на фрагменты, из которых уходит НАЗВАНИЕ ОБЪЕКТА. А
        весь замеренный выигрыш поиска держится на объекте: architect.md §11 —
        BM25 69% @1 против 41% у FRIDA именно на редких термах; §10.1 — заголовок
        вместо нарезанной идеи это ранг 26 против ранга 1. Переизмельчённый
        фрагмент = тот же заголовок, только их теперь пять.

    Отсюда метрика: split_ratio = идей модели / идей эталона. >1 — перерез, плохо.

ЧТО ПРОВЕРЯЕТ ЦИТАТА
    anchor-приём из прошлого прогона (annotation/README:39): цитата обязана
    находиться в теле темы ПОДСТРОКОЙ. Ловит галлюцинации намертво и бесплатно.
    Но гранулярность НЕ ловит — пять фрагментов с честными цитатами пройдут
    валидатор идеально. Поэтому битые цитаты и перерез считаются отдельно.

ЗАПУСК
    Через -m не пойдёт: в имени файла дефисы, это не идентификатор Python.
    Только путём, из корня проекта.

    локально:  python experiments/_cut_probe_2026-08-07.py --backend local
    на VPS:    ./venv/bin/python -u experiments/_cut_probe_2026-08-07.py --backend gemma
    сравнение: python experiments/_cut_probe_2026-08-07.py --score

    Выборка (experiments/cut_sample_100.json) везёт тела тем с собой: на VPS
    posts/topics пустые, запросить там нечего.
"""
import argparse
import json
import os
import re
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
SAMPLE = HERE / "cut_sample_100.json"
# Файл промпта подменяется ключом --prompt: пример в промпте оказался сильнее
# правил (см. замер v1/v2/v3 в architect.md), и его надо уметь варьировать,
# не трогая остальной стенд.
PROMPT_FILE = os.environ.get("CUT_PROMPT", "cut_prompt.txt")
PROMPT = ""

RE_IDEA = re.compile(r"^\s*(?:[-*\d.)\s]*)ИДЕЯ\s*:\s*(.+?)\s*$", re.I)
RE_ANCH = re.compile(r"^\s*(?:[-*\d.)\s]*)ЦИТАТА\s*:\s*(.+?)\s*$", re.I)
RE_NONE = re.compile(r"^\s*НЕТ\s+ИДЕЙ\s*$", re.I)


# --------------------------------------------------------------------- разбор

def norm(s: str) -> str:
    """Свернуть пробелы и регистр. Кавычки и тире модель переставляет свободно,
    поэтому по ним не сверяемся — иначе честные цитаты будут падать."""
    s = s.replace("ё", "е").replace("Ё", "Е").lower()
    s = re.sub(r"[«»\"'`„“”]", "", s)
    s = re.sub(r"[—–−-]", "-", s)
    return re.sub(r"\s+", " ", s).strip()


def parse(raw: str, body: str, title: str = ""):
    """Текст ответа -> [{idea, anchor, anchor_ok}], + список претензий к формату.

    Строку без префикса просто выкидываем: JSON бы здесь падал целиком, а
    построчный разбор теряет одну строку и едет дальше."""
    ideas, gripes = [], []
    if raw is None:
        return ideas, ["пустой ответ"]
    if RE_NONE.search(raw):
        return ideas, []

    # Заголовок ТОЖЕ источник цитаты, и это не поблажка: правило 2 промпта прямо
    # велит считать заголовок просьбой, а модель на коротких темах только оттуда
    # цитату и берёт. Проверка искала якорь в одном body и штрафовала честные
    # цитаты — 21 идея из 231 в прогоне gemma v3 помечена ⚠️ по этой причине.
    nbody = norm(f"{title} {body}")
    cur = None
    junk = 0
    for line in raw.splitlines():
        if not line.strip():
            continue
        m = RE_IDEA.match(line)
        if m:
            if cur is not None:
                ideas.append(cur)          # идея без цитаты — тоже считаем
                gripes.append("идея без цитаты")
            cur = {"idea": m.group(1), "anchor": None, "anchor_ok": False}
            continue
        m = RE_ANCH.match(line)
        if m:
            if cur is None:
                gripes.append("цитата без идеи")
                continue
            a = m.group(1)
            cur["anchor"] = a
            cur["anchor_ok"] = norm(a) in nbody
            ideas.append(cur)
            cur = None
            continue
        junk += 1
    if cur is not None:
        ideas.append(cur)
        gripes.append("идея без цитаты")
    if junk:
        gripes.append(f"мусорных строк: {junk}")
    return ideas, gripes


def user_text(row) -> str:
    return f"ЗАГОЛОВОК: {row['title']}\n\nТЕКСТ:\n{row['body']}"


def json_to_lines(raw):
    """Ответ Gemma по схеме -> построчный формат локальной модели.

    Приводим к одному виду сразу, чтобы parse() и score() были общими: иначе
    сравнение моделей поехало бы на разнице разборщиков, а не на разнице
    нарезки. Кривой/оборванный JSON возвращаем как есть — пусть его увидит
    построчный разбор и посчитает мусорными строками, а не проглотит молча."""
    if not raw:
        return raw
    # Gemma отдаёт ВАЛИДНЫЙ JSON, обёрнутый в markdown-заборчик, даже когда
    # response_mime_type=application/json. Без снятия обёртки json.loads падает,
    # разбор уезжает на построчный, не находит ИДЕЯ: и ставит теме ноль идей —
    # так 30 тем из 100 выглядели как отказ модели, а были моим багом.
    s = raw.strip()
    if s.startswith("```"):
        s = re.sub(r"^```[a-zA-Z]*\s*", "", s)
    s = s.rstrip("`").strip()
    try:
        d = json.loads(s)
    except json.JSONDecodeError:
        return raw
    items = d.get("ideas") if isinstance(d, dict) else None
    if not items:
        return "НЕТ ИДЕЙ"
    return "\n".join(f"ИДЕЯ: {i.get('ideya','')}\nЦИТАТА: {i.get('citata','')}"
                     for i in items)


# ------------------------------------------------------------------ бэкенды

def run_local(rows, model_id, max_new=512):
    """4-bit через bitsandbytes: в 8 ГБ иначе ничего разумного не заходит."""
    import torch
    from transformers import AutoModelForCausalLM, AutoTokenizer, BitsAndBytesConfig

    tok = AutoTokenizer.from_pretrained(model_id)
    kw = {"device_map": "cuda:0", "dtype": torch.bfloat16}
    if "4bit" not in model_id.lower():
        kw["quantization_config"] = BitsAndBytesConfig(
            load_in_4bit=True, bnb_4bit_quant_type="nf4",
            bnb_4bit_compute_dtype=torch.bfloat16, bnb_4bit_use_double_quant=True)
    model = AutoModelForCausalLM.from_pretrained(model_id, **kw)
    model.eval()
    print(f"загружено: {model_id}, VRAM {torch.cuda.memory_allocated()/2**30:.2f} ГБ",
          flush=True)

    out = []
    for n, row in enumerate(rows, 1):
        msgs = [{"role": "system", "content": PROMPT},
                {"role": "user", "content": user_text(row)}]
        # return_dict=True: в transformers 5.x шаблон отдаёт BatchEncoding, а не
        # тензор, и generate() падает на .shape
        enc = tok.apply_chat_template(msgs, add_generation_prompt=True,
                                      return_dict=True, return_tensors="pt").to(model.device)
        n_in = enc["input_ids"].shape[-1]
        t0 = time.time()
        with torch.inference_mode():
            gen = model.generate(**enc, max_new_tokens=max_new, do_sample=False,
                                 pad_token_id=tok.eos_token_id)
        raw = tok.decode(gen[0][n_in:], skip_special_tokens=True)
        out.append({"topic_id": row["topic_id"], "raw": raw,
                    "sec": round(time.time() - t0, 1)})
        print(f"  [{n}/{len(rows)}] {row['topic_id']} {out[-1]['sec']}с", flush=True)
    return out


def run_gemma(rows, model_id):
    """Через клиента прошлого прогона: там уже настроен прокси под гео-блок."""
    sys.path.insert(0, str(HERE.parent))
    from annotation.LLM_requests import client          # прокси + таймауты внутри
    from google.genai import types, errors

    # 768. Сначала стояло 1024, тема упёрлась в MAX_TOKENS и вернула пустой text —
    # я принял это за safety-блок. Поднял до 2048, и стало видно, что это: модель
    # ЗАЦИКЛИВАЕТСЯ и мелет до потолка (одна тема — 227 с в одном запросе, без
    # единого 429). Зацикливается там, где резать нечего: у неё нет удобного
    # способа сказать НЕТ ИДЕЙ, и она начинает придумывать.
    # Потолок должен быть тесным: 6 идей с цитатами — это ~300 токенов, всё
    # сверху уже брак. Тесный потолок ограничивает цену зацикливания, а
    # finish_reason=MAX_TOKENS честно помечает такие темы как испорченные.
    # ГЛАВНОЕ ПРО GEMMA. Она проговаривает задачу вслух: переводит правила на
    # английский, пересказывает их планом и только потом отвечает. На шести
    # правилах преамбула съедает весь бюджет — 38 тем из 100 уходили в
    # MAX_TOKENS, не дойдя до первой идеи.
    #
    # Ни склейка промпта с телом, ни перенос его в system_instruction этого не
    # лечат — проверено, преамбула остаётся. Лечит response_schema: структурный
    # вывод не оставляет модели места на рассуждение вслух. Ровно так сделан
    # боевой раннер (LLM_requests.py:282-283), и там промпт на 4000 токенов
    # работает.
    #
    # Схему держим той же формы, что построчный вывод, и сразу приводим к нему,
    # чтобы разбор и подсчёт были общими с локальной моделью.
    from pydantic import BaseModel

    class _Idea(BaseModel):
        ideya: str
        citata: str

    class _Cut(BaseModel):
        ideas: list[_Idea]

    # Правила и пример оставляем те же, что у локальной модели, — иначе сравним
    # промпты, а не модели. Меняем только строку про формат: со схемой она
    # противоречила бы ей самой.
    sys_prompt = re.sub(
        r"Отвечай только строками.*?правил\.",
        "Верни JSON по заданной схеме: ideya — формулировка идеи, "
        "citata — дословная цитата. Если просьб нет, верни пустой список.",
        PROMPT, flags=re.S)

    cfg = types.GenerateContentConfig(
        temperature=0.0, max_output_tokens=768, system_instruction=sys_prompt,
        response_mime_type="application/json", response_schema=_Cut)
    out = []
    for n, row in enumerate(rows, 1):
        payload = user_text(row)
        raw, err, n429, t0 = None, None, 0, time.time()
        for attempt in range(4):
            try:
                r = client.models.generate_content(model=model_id, contents=payload,
                                                   config=cfg)
                raw, err = r.text, None      # СБРОС: иначе ошибка прошлой
                                             # попытки остаётся при удачной этой
                if raw is None:
                    # Пустой ответ — это НЕ то же, что сетевая ошибка: safety-фильтр
                    # не лечится ретраями, а finish_reason говорит, он ли это.
                    fr, parts = None, []
                    if getattr(r, "candidates", None):
                        c = r.candidates[0]
                        fr = getattr(c, "finish_reason", None)
                        parts = [p.text for p in getattr(getattr(c, "content", None),
                                                         "parts", None) or [] if p.text]
                    # При MAX_TOKENS r.text пуст, а куски текста есть — забираем их,
                    # иначе не отличить обрыв от зацикливания модели.
                    raw = "".join(parts) or None
                    err = f"empty finish_reason={fr} feedback={getattr(r, 'prompt_feedback', None)}"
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
            err = f"429 не отпустил за 4 попытки"
        out.append({"topic_id": row["topic_id"], "raw": json_to_lines(raw),
                    "raw_json": raw, "err": err,
                    "n429": n429, "sec": round(time.time() - t0, 1)})
        print(f"  [{n}/{len(rows)}] {row['topic_id']} {out[-1]['sec']}с"
              f"{f' 429x{n429}' if n429 else ''}"
              f"{' ОШИБКА ' + str(err) if err else ''}", flush=True)
        # TPM 16000 душит раньше, чем RPM 30: ~500 токенов на запрос * 30 = 15000,
        # то есть на 30 RPM мы стоим ровно на лимите и ловим 429. 15 RPM — с запасом.
        time.sleep(4.0)
    return out


# ------------------------------------------------------------------- разбор

def score(rows, results, label):
    by_id = {r["topic_id"]: r for r in rows}
    n_ideas = n_anchor_bad = n_empty = n_err = 0
    gripes_total = 0
    gold_rows = []
    per_stratum = {}

    for res in results:
        row = by_id[res["topic_id"]]
        # Пересобираем построчный вид из сохранённого JSON: правка разборщика
        # тогда не требует нового прогона по API.
        if res.get("raw_json"):
            res = dict(res, raw=json_to_lines(res["raw_json"]))
        # Судим по наличию текста, а не по err: при MAX_TOKENS err выставлен, но
        # частичный текст есть и его надо разобрать.
        if res["raw"] is None:
            n_err += 1
            continue
        ideas, gripes = parse(res["raw"], row["body"], row["title"])
        gripes_total += len(gripes)
        n_ideas += len(ideas)
        n_anchor_bad += sum(1 for i in ideas if not i["anchor_ok"])
        if not ideas:
            n_empty += 1
        st = per_stratum.setdefault(row["stratum"], [0, 0])
        st[0] += 1
        st[1] += len(ideas)
        if row["gold_ideas"]:
            gold_rows.append((row, len(ideas), len(row["gold_ideas"])))

    ok = len(results) - n_err
    print(f"\n=== {label} ===")
    print(f"тем обработано: {ok}/{len(results)}   ошибок/блокировок: {n_err}")
    print(f"идей всего: {n_ideas}   в среднем на тему: {n_ideas/max(ok,1):.2f}")
    print(f"тем без единой идеи: {n_empty}")
    print(f"битых цитат: {n_anchor_bad} из {n_ideas}"
          f" ({100*n_anchor_bad/max(n_ideas,1):.1f}%)   претензий к формату: {gripes_total}")

    print("\nидей на тему по длине темы:")
    for name in ("gold", "s1_lt300", "s2_300_600", "s3_600_1200", "s4_1200_2000", "s5_ge2000"):
        if name in per_stratum:
            c, i = per_stratum[name]
            print(f"  {name:14s} {i/c:5.2f}  ({c} тем)")

    if gold_rows:
        over = sum(1 for _, m, g in gold_rows if m > g)
        under = sum(1 for _, m, g in gold_rows if m < g)
        exact = sum(1 for _, m, g in gold_rows if m == g)
        tm = sum(m for _, m, _ in gold_rows)
        tg = sum(g for _, _, g in gold_rows)
        print(f"\nпротив ручной нарезки ({len(gold_rows)} тем):")
        print(f"  идей: модель {tm}, эталон {tg}   split_ratio = {tm/tg:.2f}")
        print(f"  точно {exact}, перерез {over}, недорез {under}")
        print("  потемно (модель/эталон):")
        for row, m, g in sorted(gold_rows, key=lambda x: -(x[1] - x[2])):
            flag = "ПЕРЕРЕЗ" if m > g else ("недорез" if m < g else "ok")
            print(f"    {m}/{g}  {flag:8s} {row['title'][:52]}")
    return dict(label=label, ideas=n_ideas, topics=ok, errors=n_err,
                anchor_bad=n_anchor_bad, empty=n_empty)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--backend", choices=("local", "gemma"))
    ap.add_argument("--model", default=None)
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--prompt", default=PROMPT_FILE, help="файл промпта в experiments/")
    ap.add_argument("--tag", default="", help="суффикс имени выдачи, чтобы не затирать")
    ap.add_argument("--score", action="store_true", help="только сравнить готовые выдачи")
    # Итерация промпта идёт по горстке трудных тем, а не по всей сотне: полный
    # прогон стоит 20 минут и упирается в 429, а проверять надо ровно то, что
    # сломалось. Список — architect_probe/cut_hard_cases.tsv.
    ap.add_argument("--ids", default="", help="только эти topic_id: 1,2,3 или путь к tsv")
    args = ap.parse_args()

    global PROMPT
    PROMPT = (HERE / args.prompt).read_text(encoding="utf-8")
    rows = json.loads(SAMPLE.read_text(encoding="utf-8"))

    if args.score:
        for f in sorted(HERE.glob("cut_out_*.json")):
            score(rows, json.loads(f.read_text(encoding="utf-8")), f.stem)
        return

    if args.ids:
        if os.path.exists(args.ids):
            want = {int(ln.split("\t")[0]) for ln in open(args.ids, encoding="utf-8")
                    if ln.strip() and not ln.startswith("#")}
        else:
            want = {int(x) for x in args.ids.replace(" ", "").split(",") if x}
        todo = [r for r in rows if r["topic_id"] in want]
        missing = want - {r["topic_id"] for r in todo}
        if missing:
            print(f"нет в выборке: {sorted(missing)}", flush=True)
    else:
        todo = rows[:args.limit] if args.limit else rows
    if args.backend == "local":
        model_id = args.model or "unsloth/Qwen3-4B-Instruct-2507-bnb-4bit"
        res = run_local(todo, model_id)
    else:
        model_id = args.model or "models/gemma-4-31b-it"
        res = run_gemma(todo, model_id)

    tag = re.sub(r"[^a-z0-9]+", "_", model_id.lower()).strip("_")
    out = HERE / f"cut_out_{args.backend}_{tag}{args.tag}.json"
    out.write_text(json.dumps(res, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"\nсырьё: {out}")
    score(rows, res, f"{args.backend}: {model_id}")


if __name__ == "__main__":
    main()
