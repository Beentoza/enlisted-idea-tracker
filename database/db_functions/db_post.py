from sqlalchemy import update, select, func
from sqlalchemy.dialects.postgresql import insert

from database.models.Posts import Post
from database.models.Users import User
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

    author_id СОЗНАТЕЛЬНО не пишется: это ВНУТРЕННИЙ id, его проставляет
    resolve_post_authors отдельным проходом. Его нет ни в values, ни в set_ —
    перекраул поста не затрёт уже разрешённую ссылку. Форумные же author_user_id
    и reply_to_post_number пишем сразу.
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
        set_=values,                        # forum_post_id / author_id в set_ не попадают
    )
    session.execute(stmt)
    logger.debug(f"Upserted post {forum_post_id} (topic {topic_id})")


def resolve_post_authors(session):
    """Батч-резолв автора: форумный author_user_id → внутренний author_id (users.id).
    Один UPDATE ... FROM users, идемпотентно (guard author_id IS NULL). См.
    аналог resolve_topic_authors. Возвращает число обновлённых строк.
    """
    stmt = (
        update(Post)
        .where(Post.author_id.is_(None))
        .where(Post.author_user_id == User.user_id)
        .values(author_id=User.id)
    )
    result = session.execute(stmt)
    logger.info(f"resolve_post_authors: проставлено author_id у {result.rowcount} постов")
    return result.rowcount


def count_topic_posts(session, topic_id):
    logger.debug("Called function")
    return session.execute(
        select(func.count()).select_from(Post).where(Post.topic_id == topic_id)
    ).scalar()
