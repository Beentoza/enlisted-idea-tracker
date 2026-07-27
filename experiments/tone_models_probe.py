"""Один промпт тона — три модели. Кто лучше проставляет теги.

ИДЕЯ (Кирилла): тон не привязан к автору и месяцу — пост можно тегировать в любой
пачке. Значит проход тона можно вынести на ОТДЕЛЬНУЮ модель, а gemini-lite оставить
на темы, где он нужен. Заодно это разгружает дневную квоту.

Замер отдельного прохода тона на flash-lite (27.07, голдсет, 26 резких из 103):
    только тон, соло   строго 83.5  недобор 2
    только тон, батч   строго 91.3  недобор 6
    полный промпт соло строго 91.3  недобор 6
    полный промпт батч строго 88.3  недобор 11
То есть вынос тона в отдельный проход уже дал качество соло по цене батча.
Здесь проверяем, не сделает ли другая модель это ещё лучше или дешевле.

Модели:
    lite      gemini-3.1-flash-lite  — прямой Google, эталон
    gemma     gemma-4-31b-it         — прямой Google, отдельная квота
    nemotron  nvidia/nemotron-3-super-120b-a12b:free — OpenRouter (ключ AI_KEY)

Промпт тона берётся из experiments/tone_only_probe.py — один и тот же для всех,
иначе сравнивались бы модель И текст сразу.

    .venv\\Scripts\\python.exe -u -m experiments.tone_models_probe
    .venv\\Scripts\\python.exe -u -m experiments.tone_models_probe lite gemma
"""
import json
import os
import sys
import time
from pathlib import Path

import httpx
from google.genai import errors, types

from LLM_posts.LLM_requests import client, serialize
from experiments.tone_only_probe import TONE_PROMPT, ToneOut, load_gold, score

sys.stdout.reconfigure(encoding="utf-8")

HERE = Path(__file__).resolve().parent
HARSH = {"challenge", "condescend", "dismiss"}
OR_URL = "https://openrouter.ai/api/v1/chat/completions"
OR_KEY = os.getenv("AI_KEY")

MODELS = {
    "lite":     ("google", "models/gemini-3.1-flash-lite"),
    "gemma":    ("google", "models/gemma-4-31b-it"),
    "nemotron": ("openrouter", "nvidia/nemotron-3-super-120b-a12b:free"),
}
# сколько ячеек в запросе: у геммы вход всего ~13k, голдсет целиком не влезет
CHUNK = {"lite": 8, "gemma": 2, "nemotron": 4}

JSON_HINT = """

Return ONLY a JSON object, no prose, no markdown fence:
{"cells":[{"cell_id":<int>,"posts":[{"post_id":<int>,"tone":"<one of: neutral,
friendly, deescalate, challenge, condescend, dismiss, mock_dev>"}]}]}
"""


def ask_google(cells, model):
    cfg = dict(system_instruction=TONE_PROMPT, temperature=0,
               response_mime_type="application/json", response_schema=ToneOut)
    if "gemma" not in model:
        cfg["thinking_config"] = types.ThinkingConfig(thinking_budget=0)
    config = types.GenerateContentConfig(**cfg)
    payload = [{"cell_id": c["cell_id"], "posts": c["posts"]} for c in cells]
    for _ in range(4):
        try:
            if "gemma" in model:
                # гемма медленная: нестримовый коннект висит без байтов и рвётся
                parts = []
                for ch in client.models.generate_content_stream(
                        model=model, contents=serialize(payload), config=config):
                    if ch.text:
                        parts.append(ch.text)
                raw = "".join(parts)
            else:
                raw = client.models.generate_content(
                    model=model, contents=serialize(payload), config=config).text
            return json.loads(raw)
        except (httpx.HTTPError, errors.APIError) as error:
            print(f"      {type(error).__name__} -> sleep 25", flush=True)
            time.sleep(25)
        except (json.JSONDecodeError, TypeError):
            print("      плохой JSON -> ретрай", flush=True)
            time.sleep(8)
    return None


def ask_openrouter(cells, model):
    payload = [{"cell_id": c["cell_id"], "posts": c["posts"]} for c in cells]
    body = {
        "model": model,
        "messages": [{"role": "system", "content": TONE_PROMPT + JSON_HINT},
                     {"role": "user", "content": serialize(payload)}],
        "temperature": 0,
        "max_tokens": 8000,
        # nemotron по умолчанию «думает вслух» — reasoning-текст ломает JSON
        "reasoning": {"enabled": False},
        "response_format": {"type": "json_object"},
    }
    headers = {"Authorization": f"Bearer {OR_KEY}", "Content-Type": "application/json"}
    for attempt in range(5):
        try:
            resp = httpx.post(OR_URL, json=body, headers=headers, timeout=180)
        except httpx.HTTPError as error:
            print(f"      {type(error).__name__} -> sleep 20", flush=True)
            time.sleep(20)
            continue
        if resp.status_code == 429:
            print("      429 (пул забит) -> sleep 30", flush=True)
            time.sleep(30)
            continue
        if resp.status_code == 400 and "response_format" in body:
            body.pop("response_format")     # провайдер не принял — откат в plain JSON
            continue
        if resp.status_code != 200:
            print(f"      HTTP {resp.status_code}: {resp.text[:120]}", flush=True)
            time.sleep(15)
            continue
        try:
            text = resp.json()["choices"][0]["message"]["content"]
            text = text.strip().removeprefix("```json").removeprefix("```").removesuffix("```")
            return json.loads(text)
        except (json.JSONDecodeError, KeyError, IndexError, TypeError) as error:
            print(f"      разбор ответа не удался ({type(error).__name__}) -> ретрай", flush=True)
            time.sleep(10)
    return None


def run(name, cells):
    kind, model = MODELS[name]
    size = CHUNK[name]
    tags = {}
    chunks = [cells[i:i + size] for i in range(0, len(cells), size)]
    print(f"[{name}] {model}: {len(chunks)} запрос(ов) по {size} ячеек", flush=True)
    for i, chunk in enumerate(chunks, 1):
        got = ask_google(chunk, model) if kind == "google" else ask_openrouter(chunk, model)
        if not got:
            print(f"   запрос {i}/{len(chunks)}: ответа нет", flush=True)
            continue
        for cell in got.get("cells", []):
            for p in cell.get("posts", []):
                try:
                    tags[int(p["post_id"])] = p["tone"]
                except (KeyError, TypeError, ValueError):
                    pass
        print(f"   запрос {i}/{len(chunks)}: тегов всего {len(tags)}", flush=True)
        time.sleep(13)
    return tags


def main():
    want = [a for a in sys.argv[1:] if a in MODELS] or list(MODELS)
    if "nemotron" in want and not OR_KEY:
        print("AI_KEY не задан — немотрон пропускаю")
        want = [w for w in want if w != "nemotron"]

    cells, gold = load_gold()
    n_harsh = sum(1 for a in gold.values() if HARSH & set(a))
    print(f"голдсет: {len(cells)} ячеек, {len(gold)} постов, резких {n_harsh}\n")

    results, all_tags = {}, {}
    for name in want:
        tags = run(name, cells)
        all_tags[name] = {str(k): v for k, v in tags.items()}
        # голдсет здесь НЕ судья, а точка отсчёта: спорные места разбираются
        # вручную через experiments.tone_disagreements
        results[name] = score(tags, gold)
        print(f"[{name}] {results[name]}\n", flush=True)
        (HERE / "tone_models_tags.json").write_text(
            json.dumps(all_tags, ensure_ascii=False, indent=1), encoding="utf-8")

    print("=" * 78)
    print(f"{'модель':<12}{'строго':>8}{'мягко':>8}{'недобор':>9}{'ложных':>8}"
          f"{'потеряно':>10}{'neutral%':>10}")
    for name, r in results.items():
        print(f"{name:<12}{r['строго']:>8}{r['мягко']:>8}{r['недобор']:>9}"
              f"{r['ложных']:>8}{r['потеряно']:>10}{r['neutral%']:>10}")
    print(f"\nдля сравнения — полный промпт на lite: соло 91.3 / недобор 6, "
          f"батч 88.3 / недобор 11")
    print(f"резких в голдсете: {n_harsh}. Недобор — сколько ушло в neutral.")
    (HERE / "tone_models_probe.json").write_text(
        json.dumps(results, ensure_ascii=False, indent=2), encoding="utf-8")


if __name__ == "__main__":
    main()
