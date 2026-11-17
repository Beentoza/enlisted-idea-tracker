from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert

from database.models.Topics import Topic
from database.models.Users import User
from helpers.logger import internal_logger as logger


async def add_topic(
    session,
    topic_id,
    author_user_id=None,
    title=None,
    slug=None,
    category_id=None,
    tags=None,
    created_at=None,
    last_posted_at=None,
    posts_count=None,
    reply_count=None,
    highest_post_number=None,
    like_count=None,
    views=None,
    participant_count=None,
    word_count=None,
    status=None,
    pinned_at=None,
    forum="ru",
):
    """Insert or update a topic in the given session via PG UPSERT (ON CONFLICT).
    Only execute; commit/rollback belong to UnitOfWork (same contract as add_user).

    ON CONFLICT (topic_id) DO UPDATE: a re-crawl does not fail on the PK but
    refreshes title, metrics and status. A blind insert plus catching
    IntegrityError does not work: the first duplicate error aborts the whole
    page transaction, while UPSERT raises no error.
    """
    values = dict(
        author_id=select(User.id).where(User.forum == forum, User.user_id == author_user_id).scalar_subquery(),
        author_user_id=author_user_id,
        title=title,
        slug=slug,
        category_id=category_id,
        tags=tags,
        created_at=created_at,
        last_posted_at=last_posted_at,
        posts_count=posts_count,
        reply_count=reply_count,
        highest_post_number=highest_post_number,
        like_count=like_count,
        views=views,
        participant_count=participant_count,
        word_count=word_count,
        status=status,
        pinned_at=pinned_at,
    )
    stmt = insert(Topic).values(forum=forum, topic_id=topic_id, **values).on_conflict_do_update(
        index_elements=["forum", "topic_id"],
        set_=values,
    )
    internal_id = (await session.execute(stmt.returning(Topic.id))).scalar_one()
    logger.debug(f"Upserted topic {topic_id}: {title}")
    return internal_id


async def get_topic_created(session, topic_id):
    # TODO
    # почему идет сравнение с ... topic.id, а не topic.topic_id?
    # исправил*
    logger.debug("Called function")
    return (await session.execute(
        select(Topic.created_at).where(Topic.id == topic_id)
    )).scalar_one_or_none()


async def get_last_posted(session, topic_ids, forum="ru"):
    logger.debug("Called function")
    rows = (await session.execute(
        select(Topic.topic_id, Topic.last_posted_at).where(Topic.forum == forum, Topic.topic_id.in_(topic_ids))
    )).all()
    return dict(rows)
