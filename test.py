"""
Тест трёх вопросов из плана:
1. Батч на free-тире работает?
2. Gemma в батче работает?
3. Какой потолок enqueued tokens (смотри отдельно в AI Studio, тут не проверяется)

Имена полей (src, dest.inlined_responses и т.д.) могут отличаться —
сверь с ai.google.dev/gemini-api/docs/batch-mode перед запуском,
я их привожу по памяти.
"""

import os
import time
from dotenv import load_dotenv
from google import genai

load_dotenv()  # подхватывает .env из текущей директории

client = genai.Client(api_key=os.environ["GOOGLE_API_KEY"])

FLASH_LITE = "models/gemini-flash-lite-latest"
GEMMA = "models/gemma-4-26b-a4b-it"

TERMINAL_STATES = ("JOB_STATE_SUCCEEDED", "JOB_STATE_FAILED", "JOB_STATE_CANCELLED")


def make_inline_requests():
    return [
        {"contents": [{"role": "user", "parts": [{"text": f"Скажи одним словом число {i}"}]}]}
        for i in range(1, 4)
    ]


def run_batch_test(model_name: str, label: str, poll_seconds: int = 10):
    print(f"\n=== {label}: {model_name} ===")

    try:
        job = client.batches.create(model=model_name, src=make_inline_requests())
    except Exception as e:
        print(f"create() упал: {e}")
        return None

    print(f"job создан: {job.name}, state={job.state}")

    while job.state not in TERMINAL_STATES:
        time.sleep(poll_seconds)
        job = client.batches.get(name=job.name)
        print(f"  state={job.state}")

    if job.state == "JOB_STATE_SUCCEEDED":
        print("Результаты:")
        for r in job.dest.inlined_responses:
            print(" ", r)
    else:
        print("Не succeeded:", getattr(job, "error", None))

    return job


if __name__ == "__main__":
    run_batch_test(FLASH_LITE, "Flash Lite batch")
    run_batch_test(GEMMA, "Gemma batch")