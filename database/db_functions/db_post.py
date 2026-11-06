from sqlalchemy import update, select, func
from sqlalchemy.dialects.postgresql import insert

from database.models.Posts import Post
from database.models.Topics import Topic
from database.models.Users import User
from helpers.logger import internal_logger as logger


async def add_post(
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
    forum="ru",
):
    """Insert or update a post in the given session via PG UPSERT (ON CONFLICT).
    Only execute; commit/rollback belong to UnitOfWork.

    ON CONFLICT (forum_post_id) DO UPDATE: a re-crawl does not fail on UNIQUE
    but refreshes content, metrics and state.

    part_id/tag/theme/fit are corpus annotations written by pre_run and the
    runner. They are in neither values nor set_, so re-crawling a post does not
    overwrite existing annotations.
    """
    values = dict(
        topic_id=select(Topic.id).where(Topic.forum == forum, Topic.topic_id == topic_id).scalar_subquery(),
        author_id=select(User.id).where(User.forum == forum, User.user_id == author_user_id).scalar_subquery(),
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
    stmt = insert(Post).values(forum=forum, forum_post_id=forum_post_id, **values).on_conflict_do_update(
        index_elements=["forum", "forum_post_id"],
        set_=values,                        # forum_post_id and annotations are not in set_
    )
    await session.execute(stmt)
    logger.debug(f"Upserted post {forum_post_id} (topic {topic_id})")


async def get_posts_by_part(session, part_id):
    """Posts of one part. The only correct way to collect them.

    Only by part_id, never by min_post_id BETWEEN max_post_id: forum_post_id
    within a cell does not grow strictly with created_at, so the id ranges of
    neighbouring parts can overlap and BETWEEN would pull in posts of another
    part. min/max_post_id exist for audit and reruns; nothing reads them at
    runtime.

    ORDER BY (created_at, forum_post_id) is the same order the planner uses to
    split cells into parts. A different order here would shift post numbering
    within the part relative to the one the boundaries were computed on.
    """
    logger.debug("Called function")
    stmt = (
        select(Post.forum_post_id, Post.text_clean)
        .where(Post.part_id == part_id)
        .order_by(Post.created_at, Post.forum_post_id)
    )
    return (await session.execute(stmt)).all()


async def update_post_tag_in_part(session, part_id, post_id, tag, theme=None, fit=None):
    """Write a post's annotation without leaving the part.

    The part_id condition in WHERE is not a formality. posts.theme stores a
    theme id local to the part (1..8). If the model returns a post_id from
    another part, by hallucination or by mixing up cells in a batch, an
    unconstrained UPDATE would give this post a theme number from another
    part's vocabulary, and on the site the post would land under the wrong
    theme with no trace of why.

    rowcount = 0 means exactly that: the post is not from this part. The
    caller must count and log such rows, not swallow them.
    """
    result = await session.execute(
        update(Post)
        .values(tag=tag, theme=theme, fit=fit)
        .where(Post.forum_post_id == post_id,
               Post.part_id == part_id))
    return result.rowcount


async def count_topic_posts(session, topic_id, forum="ru"):
    logger.debug("Called function")
    return (await session.execute(
        select(func.count()).select_from(Post)
        .join(Topic, Post.topic_id == Topic.id)
        .where(Topic.forum == forum, Topic.topic_id == topic_id)
    )).scalar()
