"""Ищем стабильный размер батча для flash-lite: до скольки постов на запрос
модель отвечает без MAX_TOKENS и без дропа. Пишет результат построчно в файл.

Запуск: python -m LLM_posts._archive._batch_size_probe
"""
import json, time, sys, random
import httpx
from sqlalchemy import select, func
from google.genai import types, errors
from database.uow import UnitOfWork
from database.models.AuthorMonth import AuthorMonth
from LLM_posts.collect_posts import batch_posts_by_author_months
from LLM_posts.LLM_requests import serialize, client, SYSTEM_INSTRUCTION, BatchSummary

MODEL = "models/gemini-3.1-flash-lite"
OUT = r"C:\Users\melki\AppData\Local\Temp\claude\F--Useful-AI-Docs\d83b426b-4682-4541-b646-e09fa599f5d7\scratchpad\batch_probe.txt"
# целевые размеры батча по числу постов + повторы бордерлайна
TARGETS = [700, 900, 900, 1100, 1100, 1300, 1500]
PAUSE = 35   # RPM=5 и TPM=250k -> паузим между запросами

CFG = types.GenerateContentConfig(
    system_instruction=SYSTEM_INSTRUCTION, temperature=0,
    response_mime_type="application/json", response_schema=BatchSummary,
    thinking_config=types.ThinkingConfig(thinking_budget=0),
)


def log(line):
    print(line, flush=True)
    with open(OUT, "a", encoding="utf-8") as f:
        f.write(line + "\n")


def build_batch(target):
    # копим случайные ячейки среднего размера, пока не наберём target постов.
    # Своя короткая сессия: НЕ держим транзакцию открытой через долгий generate
    # (иначе idle_in_transaction_session_timeout=60с убьёт коннект).
    with UnitOfWork() as uow:
        rows = list(uow.session.execute(
            select(AuthorMonth.id, AuthorMonth.author_id, AuthorMonth.year_month,
                   AuthorMonth.post_count)
            .where(AuthorMonth.post_count.between(20, 500))
            .order_by(func.random()).limit(200)
        ))
    picked, total = [], 0
    for r in rows:
        picked.append((r.id, r.author_id, r.year_month, 0, 0))
        total += r.post_count
        if total >= target:
            break
    return batch_posts_by_author_months(picked)


def run_once(cells):
    for attempt in range(6):
        try:
            resp = client.models.generate_content(model=MODEL, contents=serialize(cells), config=CFG)
            break
        except httpx.HTTPError as e:
            log(f"    httpx {type(e).__name__} -> sleep 20")   # сеть/прокси дёрнулся, НЕ APIError
            time.sleep(20)
        except errors.APIError as e:
            log(f"    APIError {getattr(e,'code',None)} -> sleep 60")
            time.sleep(60)
    else:
        return "GAVE_UP", 0, 0, 0, 0
    fr = str(resp.candidates[0].finish_reason)
    inp = resp.usage_metadata.prompt_token_count
    out = resp.usage_metadata.candidates_token_count
    sent = sum(len(c["posts"]) for c in cells)
    got = -1
    try:
        by = {c.get("cell_id"): c for c in json.loads(resp.text)["cells"]}
        got = sum(len(by.get(c["cell_id"], {}).get("posts", [])) for c in cells)
    except Exception:
        pass
    return fr, inp, out, sent, got


def main():
    open(OUT, "w", encoding="utf-8").close()
    log(f"{'target':>6} {'cells':>5} {'sent':>5} {'got':>5} {'in_tok':>7} {'out_tok':>7} {'finish':>10} verdict")
    for i, t in enumerate(TARGETS):
        cells = build_batch(t)
        fr, inp, out, sent, got = run_once(cells)
        ok = (fr == "FinishReason.STOP" and got == sent)
        verdict = "OK" if ok else ("MAX_TOKENS" if "MAX_TOKENS" in fr else f"DROP({sent-got})" if got >= 0 else "BAD_JSON")
        log(f"{t:>6} {len(cells):>5} {sent:>5} {got:>5} {inp:>7} {out:>7} {fr.replace('FinishReason.',''):>10} {verdict}")
        if i < len(TARGETS) - 1:
            time.sleep(PAUSE)
    log("DONE")


if __name__ == "__main__":
    main()
