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


def update_post_tag(session, post_id, tag, theme=None, fit=None):
    """tag — тон поста; theme — id темы ячейки (0 = ни к одной), fit — core/related/none."""
    result = session.execute(
        update(PostTag)
    .values(tag=tag, theme=theme, fit=fit)
    .where(PostTag.forum_post_id==post_id))
    status = result.rowcount
    return status