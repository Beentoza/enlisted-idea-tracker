"""Спотчек формул токенов против реального count_tokens.

Запуск:  python -m LLM_posts._archive._token_formula_check

Проверяет ВХОД: реальные токены (системный промпт + сериализованные посты, ровно как
их шлёт пайплайн) против формулы round(char_sum/2.6 + 1036). Отдельно печатает,
сколько токенов сейчас весит сам промпт — если это не ~1036, константу в формуле
надо обновить (промпт мог измениться со дня замера 07-20).

ВЫХОД формулу count_tokens проверить не может (нужен реальный generate с
usage_metadata) — печатаем только оценку 28.6*post_count+172 для сверки глазами.

Только ЧИТАЕТ БД и дёргает count_tokens (без генерации). Ничего не пишет.
"""
from sqlalchemy import select, func
from database.uow import UnitOfWork
from database.models.AuthorMonth import AuthorMonth
from LLM_posts.collect_posts import batch_posts_by_author_months
from LLM_posts.LLM_requests import serialize, client, SYSTEM_INSTRUCTION

MODEL = "models/gemini-3.1-flash-lite"
SAMPLE_PER_BUCKET = 3

BUCKETS = [
    ("giant", AuthorMonth.tokens_input >= 40000),
    ("mid",  (AuthorMonth.tokens_input >= 8000) & (AuthorMonth.tokens_input < 40000)),
    ("small",(AuthorMonth.tokens_input < 8000) & (AuthorMonth.post_count > 0)),
]


def pick_sample(session):
    rows = []
    for name, cond in BUCKETS:
        stmt = (
            select(AuthorMonth.id, AuthorMonth.author_id, AuthorMonth.year_month,
                   AuthorMonth.post_count, AuthorMonth.char_sum,
                   AuthorMonth.tokens_input, AuthorMonth.tokens_output)
            .where(cond, AuthorMonth.char_sum.isnot(None))
            .order_by(func.random())
            .limit(SAMPLE_PER_BUCKET)
        )
        for r in session.execute(stmt):
            rows.append((name, r))
    return rows


def count_tokens(text):
    return client.models.count_tokens(model=MODEL, contents=text).total_tokens


def main():
    prompt_tokens = count_tokens(SYSTEM_INSTRUCTION)
    print(f"промпт сейчас = {prompt_tokens} токенов (в формуле зашито 1036)\n")

    with UnitOfWork() as uow:
        sample = pick_sample(uow.session)
        # char_sum   — что лежит в таблице (SQL-фильтр валидных постов)
        # fetch_ch   — длина постов, реально вытянутых пайплайном (get_all_topics_by_period)
        #   расходятся -> фильтр в SQL и запрос пайплайна берут разные посты
        # err% формулы считаем от fetch_ch (это то, что реально ушло в модель)
        hdr = (f"{'bucket':6} {'cell':>7} {'posts':>5} {'char_sum':>9} {'fetch_ch':>9} "
               f"{'real_in':>8} {'formula':>8} {'err%':>6}   {'out_form':>8}")
        print(hdr)
        for name, r in sample:
            data = [(r.id, r.author_id, r.year_month, r.tokens_input, r.tokens_output)]
            cells = batch_posts_by_author_months(data)
            posts = cells[0]["posts"]
            fetch_ch = sum(len(p["text"] or "") for p in posts)

            body = count_tokens(serialize(cells))
            real_in = body + prompt_tokens                 # промпт платится один раз
            formula_in = round(fetch_ch / 2.6 + 1036)      # формула от реально ушедших символов
            err = (formula_in - real_in) / real_in * 100 if real_in else 0

            out_form = round(len(posts) * 28.6 + 172)      # выход: только оценка

            print(f"{name:6} {r.id:>7} {len(posts):>5} {r.char_sum:>9} {fetch_ch:>9} "
                  f"{real_in:>8} {formula_in:>8} {err:>6.1f}   {out_form:>8}")


if __name__ == "__main__":
    main()
