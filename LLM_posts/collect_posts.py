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

