from sqlalchemy import update, select, func
from sqlalchemy.orm import aliased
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
    quoted_users=None,
    created_at=None,
    updated_at=None,
    like_count=0,
    reply_count=None,
    quote_count=None,
    reads=None,
    score=None,
    incoming_link_count=None,
    version=None,
    edit_reason=None,
    post_type=None,
    user_deleted=None,
):
    """Кладёт/обновляет пост в ПЕРЕДАННУЮ сессию через PG UPSERT (ON CONFLICT).
    Только execute — commit/rollback за UnitOfWork.

    ON CONFLICT (forum_post_id) DO UPDATE: перекраул НЕ падает на UNIQUE, а
    освежает контент/метрики/состояние.

    author_id и reply_to_id СОЗНАТЕЛЬНО не пишутся: это ВНУТРЕННИЕ id, их
    проставляют resolve_post_authors / resolve_post_replies отдельными проходами.
    Их нет ни в values, ни в set_ — перекраул поста не затрёт уже разрешённые
    ссылки. Форумные же author_user_id и reply_to_post_number пишем сразу.
    """
    values = dict(
        topic_id=topic_id,
        post_number=post_number,
        author_user_id=author_user_id,
        reply_to_post_number=reply_to_post_number,
        cooked=cooked,
        text_clean=text_clean,
        quoted_users=quoted_users,
        created_at=created_at,
        updated_at=updated_at,
        like_count=like_count,
        reply_count=reply_count,
        quote_count=quote_count,
        reads=reads,
        score=score,
        incoming_link_count=incoming_link_count,
        version=version,
        edit_reason=edit_reason,
        post_type=post_type,
        user_deleted=user_deleted,
    )
    stmt = insert(Post).values(forum_post_id=forum_post_id, **values).on_conflict_do_update(
        index_elements=["forum_post_id"],   # UNIQUE-ключ поста
        set_=values,                        # forum_post_id / author_id / reply_to_id в set_ не попадают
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


def resolve_post_replies(session):
    """Батч-резолв ответа: (topic_id, reply_to_post_number) → внутренний reply_to_id.

    Родитель — пост в ТОМ ЖЕ топике с post_number == reply_to_post_number
    (post_number уникален внутри топика). Self-join через alias. Snapshot-
    консистентно и идемпотентно (guard reply_to_id IS NULL). Гонять ПОСЛЕ того,
    как все посты топика залиты (иначе родителя может ещё не быть).

    Не нашли родителя → reply_to_id остаётся NULL. Возвращает число строк.
    """
    parent = aliased(Post)
    stmt = (
        update(Post)
        .where(Post.reply_to_id.is_(None))
        .where(Post.reply_to_post_number.isnot(None))
        .where(parent.topic_id == Post.topic_id)
        .where(parent.post_number == Post.reply_to_post_number)
        .values(reply_to_id=parent.id)
    )
    result = session.execute(stmt)
    logger.info(f"resolve_post_replies: проставлено reply_to_id у {result.rowcount} постов")
    return result.rowcount


def count_topic_posts(session, topic_id):
    logger.debug("Called function")
    return session.execute(
        select(func.count()).select_from(Post).where(Post.topic_id == topic_id)
    ).scalar()
