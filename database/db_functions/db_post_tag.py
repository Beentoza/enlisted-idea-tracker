from sqlalchemy import select, update
from helpers.logger import internal_logger as logger
from database.models.PostTag import PostTag


def get_all_topics_by_period(session, author_id, date, next_month):


    logger.debug("Called function")
    stmt = (
        select(PostTag.forum_post_id, PostTag.text_clean)
        .where(
            PostTag.author_id == author_id,
            PostTag.created_at >= date,
            PostTag.created_at < next_month,
        )
        # Без ORDER BY Postgres вправе отдать строки в любом порядке — границы
        # частей поплывут между прогонами. Порядок (created_at, forum_post_id)
        # — канон проекта: по нему режет плановик, по нему же должен собирать
        # посты раннер.
        .order_by(PostTag.created_at, PostTag.forum_post_id)
    )
    result = session.execute(stmt)
    status = result.all()
    return status


def get_posts_by_part(session, part_id):
    """Посты ОДНОЙ ЧАСТИ. Единственный законный способ их собрать.

    ТОЛЬКО по part_id и никогда по min_post_id BETWEEN max_post_id:
    forum_post_id внутри ячейки не растёт строго с created_at — 27 инверсий на
    корпусе, а у ячейки 1697 диапазоны частей 1 и 2 прямо пересекаются, и
    BETWEEN затащил бы в часть чужие посты. min/max_post_id существуют для
    аудита и перевывода, в рантайме их не читает никто.

    ORDER BY (created_at, forum_post_id) — тот же порядок, которым режет
    планировщик (plan_parts.SQL_NUM). Расхождение здесь сдвинуло бы нумерацию
    постов внутри части относительно той, по которой считались границы.
    """
    logger.debug("Called function")
    stmt = (
        select(PostTag.forum_post_id, PostTag.text_clean)
        .where(PostTag.part_id == part_id)
        .order_by(PostTag.created_at, PostTag.forum_post_id)
    )
    return session.execute(stmt).all()


def update_post_tag_in_part(session, part_id, post_id, tag, theme=None, fit=None):
    """Записать разметку поста, НЕ выходя за границы части.

    Отличие от update_post_tag — условие part_id в WHERE, и оно не формальность.
    post_tag.theme хранит локальный id темы ВНУТРИ ЧАСТИ (1..8). Если модель
    вернёт post_id из чужой части — галлюцинацией или спутав ячейки в батче —
    безусловный UPDATE записал бы этому посту номер темы из чужого словаря, и
    расхождение всплыло бы только на reduce, без следов, откуда оно.

    rowcount = 0 означает ровно это: пост не из той части. Вызывающий обязан
    такую строку посчитать и залогировать, а не проглотить.
    """
    result = session.execute(
        update(PostTag)
        .values(tag=tag, theme=theme, fit=fit)
        .where(PostTag.forum_post_id == post_id,
               PostTag.part_id == part_id))
    return result.rowcount


def update_post_tag(session, post_id, tag, theme=None, fit=None):
    """tag — тон поста; theme — id темы ячейки (0 = ни к одной), fit — core/related/none."""
    result = session.execute(
        update(PostTag)
    .values(tag=tag, theme=theme, fit=fit)
    .where(PostTag.forum_post_id==post_id))
    status = result.rowcount
    return status