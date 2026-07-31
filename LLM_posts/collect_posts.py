import datetime
from database.db_functions import db_post_tag
from database.uow import  UnitOfWork
from LLM_posts import select_cells
import constants
from helpers.logger import internal_logger as logger


def get_data(date):
    """Делаем удобную проверку для даты в PostTag"""
    if date.month == 12:
        next_month = date.replace(year=date.year + 1, month=1)
    else:
        next_month = date.replace(month=date.month + 1)

    return next_month


def posts_by_author_month(author_id, date):
    """Берем все посты конкретного автора за конкретный месяц"""
    with UnitOfWork() as uow:
        next_month = get_data(date)
        rows = db_post_tag.get_all_topics_by_period(uow.session, author_id, date, next_month) # rows полей
        logger.debug(f"Got posts for {author_id} within {date}")
        return rows

def  batch_posts_by_author_months(data):
    """Прогоняем целый батч месячных получить посты для каждого"""
    logger.info(f'Started getting posts for {data} author months')
    # на входе дается список кортежей (или 1 кортеж)

    cells = []
    for table_id, author_id, date, _, _ in data:  # список id авторов


        cell = {"cell_id": table_id, "posts": []}  # делаем ячейку для каждого автора со всеми постами
        # РЕМАРКА, добавляем id уникальный из таблицы, чтобы если попало 2 месяца одного и того же пользователя
        # LLM и не сглюковала и не соединила посты
        post_rows = posts_by_author_month(author_id, date)

        for post_id, text in post_rows:
            cell["posts"].append({"post_id": post_id, "text": text}) # добавляем каждый пост автора
        cells.append(cell)
        logger.debug(f"Author {author_id}, got {len(post_rows)}")

    logger.info(f"Got posts for {len(cells)} batches")
    return cells


def posts_by_part(part_id):
    """Посты одной части — по part_id, в порядке нарезки."""
    with UnitOfWork() as uow:
        rows = db_post_tag.get_posts_by_part(uow.session, part_id)
        logger.debug(f"Got {len(rows)} posts for part {part_id}")
        return rows


def batch_posts_by_parts(parts):
    """Части -> payload для модели. Замена batch_posts_by_author_months.

    ЧЕМ ОТЛИЧАЕТСЯ ОТ СТАРОЙ
    batch_posts_by_author_months распаковывает вход как
        for table_id, author_id, date, _, _ in data
    — пятёрка под колонки старого селектора, и берёт посты по паре
    (author_id, месяц). Селектор частей отдаёт строки другой формы, а посты
    части нельзя собрать по автору и месяцу: в месяце их несколько.

    ФОРМАТ PAYLOAD НЕ МЕНЯЕТСЯ. Модель по-прежнему получает
        {"cell_id": int, "posts": [{"post_id": int, "text": str}]}
    меняется только то, чем заполнен cell_id: теперь это author_part.id.
    Промпт и схема ответа (LLM_requests.Cell) не трогаются.

    Часть без постов в payload не попадает: пустая ячейка в запросе — это
    гарантированный «bad» на разборе ответа и сожжённый слот RPD. Вызывающий
    увидит, что частей на входе больше, чем ячеек на выходе, и обязан вернуть
    разницу в пул (см. контракт router).
    """
    logger.info(f"Started getting posts for {len(parts)} parts")
    cells = []
    for part in parts:
        post_rows = posts_by_part(part.id)
        if not post_rows:
            logger.warning(f"part {part.id} (ячейка {part.author_month_id}, "
                           f"часть {part.part_no}/{part.part_total}) без постов — "
                           f"в запрос не идёт")
            continue
        cells.append({
            "cell_id": part.id,
            "posts": [{"post_id": pid, "text": text} for pid, text in post_rows],
        })
        # Расхождение с планом — повод остановиться, а не идти дальше: значит
        # part_id разъехался с author_part.post_count после нарезки.
        if len(post_rows) != part.post_count:
            logger.warning(f"part {part.id}: постов по part_id {len(post_rows)}, "
                           f"в author_part.post_count {part.post_count}")

    logger.info(f"Got posts for {len(cells)} parts")
    return cells

