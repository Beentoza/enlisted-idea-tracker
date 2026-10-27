from sqlalchemy import update, select, func
from sqlalchemy.dialects.postgresql import insert

from database.models.Posts import Post
from helpers.logger import internal_logger as logger


def add_post(
    session,
    forum_post_id,
    topic_id,
    post_number=None,
    author_user_id=None,
    reply_to_post_number=None,
    cooked=None,
    text_clean=None,
    created_at=None,
    like_count=0,
    reads=None,
    version=None,
):
    """Кладёт/обновляет пост в ПЕРЕДАННУЮ сессию через PG UPSERT (ON CONFLICT).
    Только execute — commit/rollback за UnitOfWork.

    ON CONFLICT (forum_post_id) DO UPDATE: перекраул НЕ падает на UNIQUE, а
    освежает контент/метрики/состояние.

    part_id/tag/theme/fit — разметка корпуса, их пишут pre_run и раннер. Их нет
    ни в values, ни в set_ — перекраул поста не затрёт уже размеченное.
    """
    values = dict(
        topic_id=topic_id,
        post_number=post_number,
        author_user_id=author_user_id,
        reply_to_post_number=reply_to_post_number,
        cooked=cooked,
        text_clean=text_clean,
        created_at=created_at,
        like_count=like_count,
        reads=reads,
        version=version,
    )
    stmt = insert(Post).values(forum_post_id=forum_post_id, **values).on_conflict_do_update(
        index_elements=["forum_post_id"],   # UNIQUE-ключ поста
        set_=values,                        # forum_post_id и разметка в set_ не попадают
    )
    session.execute(stmt)
    logger.debug(f"Upserted post {forum_post_id} (topic {topic_id})")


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
        select(Post.forum_post_id, Post.text_clean)
        .where(Post.part_id == part_id)
        .order_by(Post.created_at, Post.forum_post_id)
    )
    return session.execute(stmt).all()


def update_post_tag_in_part(session, part_id, post_id, tag, theme=None, fit=None):
    """Записать разметку поста, НЕ выходя за границы части.

    Условие part_id в WHERE не формальность. posts.theme хранит локальный id
    темы ВНУТРИ ЧАСТИ (1..8). Если модель
    вернёт post_id из чужой части — галлюцинацией или спутав ячейки в батче —
    безусловный UPDATE записал бы этому посту номер темы из чужого словаря, и
    расхождение всплыло бы только на reduce, без следов, откуда оно.

    rowcount = 0 означает ровно это: пост не из той части. Вызывающий обязан
    такую строку посчитать и залогировать, а не проглотить.
    """
    result = session.execute(
        update(Post)
        .values(tag=tag, theme=theme, fit=fit)
        .where(Post.forum_post_id == post_id,
               Post.part_id == part_id))
    return result.rowcount


def count_topic_posts(session, topic_id):
    logger.debug("Called function")
    return session.execute(
        select(func.count()).select_from(Post).where(Post.topic_id == topic_id)
    ).scalar()
