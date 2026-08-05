"""Gemma-раннер в режиме ОДНОГО прогона (one-shot).

Запуск обрабатывает ровно один батч ячеек и завершается. Оркестратор
(main_dual.py) поднимает новый такой процесс каждые 60 секунд — так как один
запрос к Gemma идёт 3-4 минуты, процессы работают внахлёст (несколько
параллельно), и слоты RPM не сгорают впустую, как это было при последовательном
`while True`.

Коды возврата:
    0 — батч обработан (в пуле могут быть ещё ячейки);
    3 — свободных ячеек не осталось (пул исчерпан).
"""
from LLM_posts import collect_posts, LLM_requests
from LLM_posts._archive import select_cells
import constants
from helpers.logger import internal_logger as logger
from database.db_functions import db_authormonth, db_post_tag
from database.uow import UnitOfWork
import sys
import time

gemma_model = 'models/gemma-4-31b-it'

NO_CELLS = 3  # код возврата: свободных ячеек не осталось


def run_once() -> int:
    t0 = time.time()
    data = select_cells.gemma_cell([constants.GEMMA_TOKENS_INPUT, constants.GEMMA_TOKENS_OUTPUT, 'gemma_cell'])
    logger.info("Got cells")
    if data is None:
        logger.info("No free cells left")
        return NO_CELLS
    # --- замер батча по оценке из БД ---
    est_in = sum(r.tokens_input for r in data)
    est_out = sum(r.tokens_output for r in data)
    logger.info(f"[MEASURE] authors={len(data)} est_in={est_in} est_out={est_out}")

    cells = collect_posts.batch_posts_by_author_months(data)
    n_posts = sum(len(c["posts"]) for c in cells)
    logger.info("Got posts")
    response = LLM_requests.compress(LLM_requests.serialize(cells), llm_model=gemma_model)
    logger.info("Got response from AI")

    validate_response = LLM_requests.format_answer(response)
    if not validate_response:
        logger.warning(f"{gemma_model} couldn't validate and json cells") # повесить на те столбцы ретрай и начать заново
        with UnitOfWork() as uow:
            for i in range(len(cells)):
                db_authormonth.cell_failed_status(uow.session, cells[i]["cell_id"])
        return 0
    logger.info("Response validated")

    ok, bad, partial = LLM_requests.partition_cells(cells, validate_response)
    dt = time.time() - t0
    logger.info(f"[MEASURE] authors={len(data)} posts={n_posts} est_in={est_in} est_out={est_out} "
                f"ok={len(ok)} partial={len(partial)} bad={len(bad)} dt={dt:.1f}s")

    with UnitOfWork() as uow:
        for got in ok:                                    # целые ячейки -> теги в БД
            db_authormonth.cell_success_status(uow.session, got["cell_id"], got.get("summary"), got.get("themes"))
            for post in got["posts"]:
                db_post_tag.update_post_tag(uow.session, post["post_id"], post["tone"],
                                            post.get("theme"), post.get("fit"))
        for got in partial:                               # дроп >=6%: теги пишем, сводку нет
            for post in got["posts"]:
                db_post_tag.update_post_tag(uow.session, post["post_id"], post["tone"],
                                            post.get("theme"), post.get("fit"))
            db_authormonth.cell_failed_status(uow.session, got["cell_id"])
        for cell in bad:                                  # не вернулась -> failed; соло-прогон по retries>=1 заберёт отдельно
            db_authormonth.cell_failed_status(uow.session, cell["cell_id"])
    return 0


if __name__ == "__main__":   # при импорте sys.exit убил бы процесс-импортёр
    sys.exit(run_once())
