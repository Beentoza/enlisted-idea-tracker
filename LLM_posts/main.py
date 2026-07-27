from LLM_posts import select_cells, collect_posts, LLM_requests
import constants
from helpers.logger import internal_logger as logger
from database.db_functions import db_authormonth, db_post_tag
from database.uow import UnitOfWork
import time

gemini_first_cell = 'models/gemini-3.1-flash-lite'

def router():

    while True:
        data = select_cells.gemini_first_cell([constants.GEMINI_TOKENS_INPUT, constants.GEMINI_TOKENS_OUTPUT, 'gemini_first_cell'])
        logger.info("Got cells")
        if data is None:
            break
        cells = collect_posts.batch_posts_by_author_months(data)
        logger.info("Got posts")
        response = LLM_requests.compress(LLM_requests.serialize(cells), llm_model=gemini_first_cell)
        logger.info("Got response from AI")

        validate_response = LLM_requests.format_answer(response)
        if not validate_response:
            logger.warning(f"{gemini_first_cell} couldn't validate and json cells") # повесить на те столбцы ретрай и начать заново
            with UnitOfWork() as uow:
                for i in range(len(cells)):
                    db_authormonth.cell_failed_status(uow.session, cells[i]["cell_id"])
            continue
        logger.info("Response validated")

        ok, bad, partial = LLM_requests.partition_cells(cells, validate_response)
        logger.info(f"{gemini_first_cell} cells ok={len(ok)} partial={len(partial)} bad={len(bad)}")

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


if __name__ == "__main__":   # иначе любой импорт модуля запустил бы боевой прогон
    router()