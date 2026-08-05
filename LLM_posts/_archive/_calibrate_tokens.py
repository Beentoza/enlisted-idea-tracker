"""Калибровка формул токенов по реальным данным. Только читает БД.

ВХОД:  body = count_tokens(serialize) для выборки ячеек. Фитим body ≈ char_sum/k + m*posts
       (маркеры [post_id] дают линейный по числу постов довесок). Полный вход =
       prompt_tokens + body.
ВЫХОД: реальный generate на МЕЛКИХ ячейках (posts<=OUT_MAX, где дропов нет),
       берём usage_metadata.candidates_token_count. Фитим out ≈ p*posts + b.
       Ячейки с дропом (вернула не все посты) в фит НЕ идут.

Запуск: python -m LLM_posts._archive._calibrate_tokens
"""
import json
from sqlalchemy import select, func
from google.genai import types
from database.uow import UnitOfWork
from database.models.AuthorMonth import AuthorMonth
from LLM_posts.collect_posts import batch_posts_by_author_months
from LLM_posts.LLM_requests import serialize, client, SYSTEM_INSTRUCTION

MODEL = "models/gemini-3.1-flash-lite"
N_INPUT = 30          # ячеек на фит входа (count_tokens, дёшево)
N_OUTPUT = 16         # ячеек на фит выхода (реальный generate)
OUT_MIN, OUT_MAX = 15, 250   # диапазон постов для выхода: хватает разброса, дропов нет


def solve2(a11, a12, a21, a22, b1, b2):
    det = a11 * a22 - a12 * a21
    return (b1 * a22 - a12 * b2) / det, (a11 * b2 - b1 * a21) / det


def fetch_cell(r):
    data = [(r.id, r.author_id, r.year_month, 0, 0)]
    return batch_posts_by_author_months(data)[0]["posts"]


def count_in(text):
    return client.models.count_tokens(model=MODEL, contents=text).total_tokens


def real_generate(text):
    cfg = types.GenerateContentConfig(
        system_instruction=SYSTEM_INSTRUCTION, temperature=0,
        response_mime_type="application/json", response_schema=None,
        thinking_config=types.ThinkingConfig(thinking_budget=0),
    )
    resp = client.models.generate_content(model=MODEL, contents=text, config=cfg)
    fr = resp.candidates[0].finish_reason
    out_tok = resp.usage_metadata.candidates_token_count
    try:
        got = len(json.loads(resp.text)["cells"][0]["posts"])
    except Exception:
        got = -1
    return fr, out_tok, got


def sample(session, cond, n):
    stmt = (select(AuthorMonth.id, AuthorMonth.author_id, AuthorMonth.year_month,
                   AuthorMonth.post_count, AuthorMonth.char_sum)
            .where(cond, AuthorMonth.char_sum.isnot(None))
            .order_by(func.random()).limit(n))
    return list(session.execute(stmt))


def main():
    prompt_tokens = count_in(SYSTEM_INSTRUCTION)
    print(f"prompt_tokens (реальный вес системного промпта) = {prompt_tokens}\n")

    with UnitOfWork() as uow:
        # ---------- ВХОД ----------
        rows = sample(uow.session, AuthorMonth.post_count > 0, N_INPUT)
        Scc = Scp = Spp = Scy = Spy = 0.0
        print("--- ВХОД (body = count_tokens) ---")
        print(f"{'cell':>7} {'posts':>5} {'char':>8} {'body':>7}")
        pts = []
        for r in rows:
            posts = fetch_cell(r)
            c, p = float(r.char_sum), float(len(posts))
            y = float(count_in(serialize([{"cell_id": r.id, "posts": posts}])))
            pts.append((r.id, p, c, y))
            Scc += c * c; Scp += c * p; Spp += p * p; Scy += c * y; Spy += p * y
            print(f"{r.id:>7} {int(p):>5} {int(c):>8} {int(y):>7}")
        a, m = solve2(Scc, Scp, Scp, Spp, Scy, Spy)
        k = 1 / a
        maxerr = max(abs((a*c + m*p - y) / y) for _, p, c, y in pts) * 100
        print(f"\nВХОД fit:  body = char/{k:.3f} + {m:.2f}*posts   (max err {maxerr:.1f}%)")
        print(f"  => tokens_input = round(char_sum/{k:.3f} + {m:.2f}*post_count + {prompt_tokens})\n")

        # ---------- ВЫХОД ----------
        rows = sample(uow.session,
                      (AuthorMonth.post_count >= OUT_MIN) & (AuthorMonth.post_count <= OUT_MAX),
                      N_OUTPUT)
        n = Sx = Sy = Sxx = Sxy = 0.0
        print("--- ВЫХОД (реальный generate) ---")
        print(f"{'cell':>7} {'sent':>5} {'got':>5} {'finish':>8} {'out_tok':>8}")
        for r in rows:
            posts = fetch_cell(r)
            fr, out_tok, got = real_generate(serialize([{"cell_id": r.id, "posts": posts}]))
            drop = "" if got == len(posts) else "  DROP/skip"
            print(f"{r.id:>7} {len(posts):>5} {got:>5} {str(fr):>8} {out_tok:>8}{drop}")
            if got != len(posts) or str(fr) != "FinishReason.STOP":
                continue
            x, y = float(len(posts)), float(out_tok)
            n += 1; Sx += x; Sy += y; Sxx += x * x; Sxy += x * y
        if n >= 2:
            slope = (n * Sxy - Sx * Sy) / (n * Sxx - Sx * Sx)
            intercept = (Sy - slope * Sx) / n
            print(f"\nВЫХОД fit:  tokens_output = round({slope:.2f}*post_count + {intercept:.0f})")
            print(f"  (в таблице сейчас: 28.6*posts + 172)")
        else:
            print("\nВЫХОД: слишком мало чистых точек для фита")


if __name__ == "__main__":
    main()
