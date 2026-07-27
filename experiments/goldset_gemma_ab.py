"""То же сравнение промптов и режимов, но на Gemma — она гонит 90% ячеек в бою.

Отличия от flash-lite (см. gemma-production-run-findings):
  - обязателен СТРИМ: не-стрим коннект рвётся на длинной генерации;
  - `thinking_config` запрещён (400 INVALID_ARGUMENT);
  - TPM 14-15k входа: после жирного запроса надо ждать минуту, иначе 429;
  - выход ~35 ток/с, то есть всё это медленно.
Режим `bigbatch` тут НЕ гоняем: 531 пост это ~40k входа, в TPM Gemma не влезает.

Запуск из корня проекта:  python -m experiments.goldset_gemma_ab
"""
import json
import sys
import time

from google.genai import errors, types

from LLM_posts.LLM_requests import BatchSummary, client, serialize
from experiments.goldset_prompt_ab import PROMPTS, load_gold, load_prompt, score

sys.stdout.reconfigure(encoding="utf-8")

MODEL = "models/gemma-4-31b-it"
PAUSE_SOLO = 10    # сек между мелкими запросами
PAUSE_BATCH = 45   # сек между батчами по 3 ячейки (~6k входа): TPM 14-15k
CHUNK = 3          # ячеек в батче: 8 разом в TPM Геммы не влезают вообще


def ask_gemma(cells, prompt: str) -> dict:
    config = types.GenerateContentConfig(
        system_instruction=prompt,
        temperature=0,
        response_mime_type="application/json",
        response_schema=BatchSummary,
        # thinking_config НЕ ставим — Gemma его не принимает
    )
    for attempt in range(5):
        try:
            parts, finish = [], None
            for chunk in client.models.generate_content_stream(
                    model=MODEL, contents=serialize(cells), config=config):
                if chunk.text:
                    parts.append(chunk.text)
                if chunk.candidates and chunk.candidates[0].finish_reason:
                    finish = chunk.candidates[0].finish_reason
            text = "".join(parts)
        except errors.APIError as error:
            code = getattr(error, "code", None)
            wait = 65 if code == 429 else 25
            print(f"    APIError {code} -> sleep {wait}")
            time.sleep(wait)
            continue
        except Exception as error:                      # обрыв стрима и прочее
            print(f"    {type(error).__name__}: {error} -> sleep 25")
            time.sleep(25)
            continue

        if finish != types.FinishReason.STOP:
            print(f"    finish={finish} -> ретрай")
            time.sleep(20)
            continue
        try:
            out = {}
            for cell in json.loads(text)["cells"]:
                for post in cell.get("posts", []):
                    out[int(post["post_id"])] = post["tone"]
            return out
        except (json.JSONDecodeError, KeyError, TypeError, ValueError) as error:
            print(f"    плохой JSON ({error}) -> ретрай")
            time.sleep(15)
    return {}


def main():
    cells, gold = load_gold()
    print(f"голдсет: {len(cells)} ячеек / {len(gold)} постов, модель {MODEL}")

    # что гоняем: аргументы вида v1_solo / v1_batch3; по умолчанию батчи обеих
    # версий плюс контрольный соло (проверить дрейф между окнами времени)
    runs = [a for a in sys.argv[1:] if "_" in a] or ["v1_batch3", "v3_batch3", "v1_solo"]
    harsh = {"challenge", "condescend", "dismiss"}

    results = {}
    for label in runs:
        version, mode = label.split("_", 1)
        prompt = load_prompt(PROMPTS[version])
        t0 = time.time()
        tags = {}
        if mode == "solo":
            for cell in cells:
                tags.update(ask_gemma([cell], prompt))
                time.sleep(PAUSE_SOLO)
        else:                                    # батч по CHUNK ячеек
            for i in range(0, len(cells), CHUNK):
                tags.update(ask_gemma(cells[i:i + CHUNK], prompt))
                time.sleep(PAUSE_BATCH)
        r = score(tags, gold)
        # недобор по ПЕРВОЙ метке: старая метрика считала пропуском и посты,
        # где gold = "neutral|challenge", т.е. где neutral и есть верный ответ
        r["undershoot"] = sum(1 for pid, alts in gold.items()
                              if alts[0] in harsh and tags.get(pid) == "neutral")
        results[label] = r
        print(f"[run] {label:<10} строго {r['strict_pct']:>5}%  мягко {r['lenient_pct']:>5}%  "
              f"недобор {r['undershoot']:>2}  ложных {r['false_harsh']:>2}  "
              f"потеряно {r['dropped']:>3}  ({time.time() - t0:.0f}s)", flush=True)

    print("\n" + "=" * 70)
    print(f"{'прогон':<10} {'строго':>8} {'мягко':>8} {'недобор':>9} {'ложных':>8} {'потеряно':>9}")
    for label, r in results.items():
        print(f"{label:<10} {r['strict_pct']:>7}% {r['lenient_pct']:>7}% "
              f"{r['undershoot']:>9} {r['false_harsh']:>8} {r['dropped']:>9}")


if __name__ == "__main__":
    main()
