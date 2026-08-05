"""A/B: что рушит выдачу — число ПОСТОВ или число ЯЧЕЕК в батче?
Фиксируем посты, меняем число ячеек. Плюс одиночные гиганты.
Пишет построчно в файл. Запуск: python -m LLM_posts._archive._batch_ab_probe
"""
import json, time
import httpx
from sqlalchemy import select, func
from google.genai import types, errors
from database.uow import UnitOfWork
from database.models.AuthorMonth import AuthorMonth
from LLM_posts.collect_posts import batch_posts_by_author_months
from LLM_posts.LLM_requests import serialize, client, SYSTEM_INSTRUCTION, BatchSummary

MODEL = "models/gemini-3.1-flash-lite"
OUT = r"C:\Users\melki\AppData\Local\Temp\claude\F--Useful-AI-Docs\d83b426b-4682-4541-b646-e09fa599f5d7\scratchpad\ab_probe.txt"
PAUSE = 35
# (posts_target, cells_target) — decisive pairs держат посты, меняют ячейки
CONFIGS = [
    (700, 1), (700, 1),      # 1 гигант ~700 постов
    (700, 2), (700, 2),
    (700, 15), (700, 15),
    (400, 2),
    (400, 10),
    (500, 1),
]

CFG = types.GenerateContentConfig(
    system_instruction=SYSTEM_INSTRUCTION, temperature=0,
    response_mime_type="application/json", response_schema=BatchSummary,
    thinking_config=types.ThinkingConfig(thinking_budget=0),
)


def log(line):
    print(line, flush=True)
    with open(OUT, "a", encoding="utf-8") as f:
        f.write(line + "\n")


def build(posts_target, cells_target):
    if cells_target == 1:
        lo, hi = int(posts_target * 0.85), int(posts_target * 1.4)
    else:
        avg = posts_target / cells_target
        lo, hi = max(15, int(avg * 0.6)), int(avg * 1.5)
    with UnitOfWork() as uow:
        rows = list(uow.session.execute(
            select(AuthorMonth.id, AuthorMonth.author_id, AuthorMonth.year_month)
            .where(AuthorMonth.post_count.between(lo, hi))
            .order_by(func.random()).limit(cells_target * 4 + 4)
        ))
    picked = [(r.id, r.author_id, r.year_month, 0, 0) for r in rows[:cells_target]]
    return batch_posts_by_author_months(picked)


def run_once(cells):
    for _ in range(6):
        try:
            resp = client.models.generate_content(model=MODEL, contents=serialize(cells), config=CFG)
            break
        except httpx.HTTPError as e:
            log(f"    httpx {type(e).__name__} -> sleep 20"); time.sleep(20)
        except errors.APIError as e:
            log(f"    APIError {getattr(e,'code',None)} -> sleep 60"); time.sleep(60)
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
    log(f"{'want_p':>6} {'want_c':>6} {'cells':>5} {'sent':>5} {'got':>5} {'in':>7} {'out':>7} {'finish':>10} verdict")
    for i, (pt, ct) in enumerate(CONFIGS):
        cells = build(pt, ct)
        fr, inp, out, sent, got = run_once(cells)
        ok = (fr == "FinishReason.STOP" and got == sent)
        verdict = "OK" if ok else ("MAX_TOKENS" if "MAX_TOKENS" in fr else f"DROP({sent-got})" if got >= 0 else "BAD_JSON")
        log(f"{pt:>6} {ct:>6} {len(cells):>5} {sent:>5} {got:>5} {inp:>7} {out:>7} {fr.replace('FinishReason.',''):>10} {verdict}")
        if i < len(CONFIGS) - 1:
            time.sleep(PAUSE)
    log("DONE")


if __name__ == "__main__":
    main()
