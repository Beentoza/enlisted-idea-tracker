from LLM_posts import collect_posts, LLM_requests
from LLM_posts._archive import select_cells
import constants
from helpers.logger import internal_logger as logger
from database.db_functions import db_authormonth, db_post_tag
from database.uow import UnitOfWork


gemini_first_cell = 'models/gemini-3.1-flash-lite'







def get_cells() -> list:
    """Собираеем ячейки, которые подходят под ограничения модели"""
    data = select_cells.gemini_first_cell(
        [constants.GEMINI_TOKENS_INPUT, constants.GEMINI_TOKENS_OUTPUT, 'gemini_first_cell'])
    logger.info("Got cells")
    return data

def get_posts(data):
    """Собираем все посты(сообщения) из ячеек, которые выбрлаи"""
    posts = collect_posts.batch_posts_by_author_months(data)
    logger.info("Got posts")
    return posts


def request_llm(posts):
    """Делаем запрос к ЛЛМ"""
    response = LLM_requests.compress(LLM_requests.serialize(posts), llm_model=gemini_first_cell)
    logger.info("Got response from AI")
    return response


def validate_llm_response(response):
    """Проверяем ответ ЛЛМ на json, кол-во утерянных постов, все ли ячейки вернула и т п"""
    validate_response = LLM_requests.format_answer(response)
    if not validate_response:
        logger.warning(
            f"{gemini_first_cell} couldn't validate and json posts")  # повесить на те столбцы ретрай и начать заново
        return False
    return validate_response


def mark_failed_cells(posts):
    """Проваленных ячейки мы откидываем"""
    with UnitOfWork() as uow:
        for i in range(len(posts)):
            db_authormonth.cell_failed_status(uow.session, posts[i]["cell_id"])
    logger.info("Response validated")


def route_cells(ok, partial, bad):
    """
    Расскидываем ячейки и посты в БД:
    - ok - ячейка вернулась с меньше, чем 6% потерянных постов.
    Меняем тег и саммари, также меняем теги для всех вернувшихся постов
    - parital - больше 6% потерь постов, ячейку проставляем как проваленную, но при этом
    в постах все равно проставляем теги, где LLM вернула ответ
    - bad - ячейка не вернулась полностью, ставим failed статус на ячейку и посты не трогаем
    """
    with UnitOfWork() as uow:
        for got in ok:
            db_authormonth.cell_success_status(uow.session, got["cell_id"], got.get("summary"), got.get("themes"))
            for post in got["posts"]:
                db_post_tag.update_post_tag(uow.session, post["post_id"], post["tone"],
                                            post.get("theme"), post.get("fit"))
        for got in partial:
            for post in got["posts"]:
                db_post_tag.update_post_tag(uow.session, post["post_id"], post["tone"],
                                            post.get("theme"), post.get("fit"))
            db_authormonth.cell_failed_status(uow.session, got["cell_id"])
        for cell in bad:
            db_authormonth.cell_failed_status(uow.session, cell["cell_id"])


def router():
    """основная функция, которая дергает за нитки"""
    while True:
        cells = get_cells()
        if not cells:
            break

        posts = get_posts(cells)
        if not posts:
            logger.warning(f"got cells, but didn't found posts")
            continue

        response = request_llm(posts)
        validate_response =  validate_llm_response(response)
        if not validate_response:
            mark_failed_cells(posts)
            continue

        ok, bad, partial = LLM_requests.partition_cells(posts, validate_response)
        logger.info(f"posts ok={len(ok)} partial={len(partial)} bad={len(bad)}")
        route_cells(ok, partial, bad)




if __name__ == "__main__":   # иначе любой импорт модуля запустил бы боевой прогон
    router()