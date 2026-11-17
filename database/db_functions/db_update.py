"""Database layer for the updates table: writes from the news crawl."""
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from database.models.Updates import Update
from helpers.logger import internal_logger as logger

async def add_update(session, news_id, title, text, published_at, site_tag=None, images=None, lang="ru"):
    """Insert or update a news item in the given session via PG UPSERT.
    Only execute; commit/rollback belong to UnitOfWork (same contract as add_topic).

    ON CONFLICT (news_id) DO UPDATE makes a crawl restart idempotent: an
    interrupted run catches up on the rest and refreshes what was already
    written instead of failing on the primary key.

    The required arguments mirror NOT NULL. add_topic has defaults for every
    field because they are nullable in topics, while a news item without a
    title, text or date is never stored: the parser rejects it, so it should
    never reach this function with None.

    site_tag gets no special treatment in set_: it mirrors the site too, and
    if an editor removed the tag, a re-crawl must remove it here as well.
    """
    values = dict(title=title, text=text, site_tag=site_tag,
                  images=list(images or []), published_at=published_at)
    stmt = insert(Update).values(news_id=news_id, lang=lang, **values).on_conflict_do_update(
        index_elements=["lang", "news_id"],
        set_=values,
    )
    await session.execute(stmt)
    logger.debug(f"Upserted news {news_id}: {title}")


async def get_stored_news_ids(session, lang="ru"):
    """Ids of news already stored in the database, for an incremental run.

    Returns a set: the crawl checks the news list against it before opening an
    article, so what is saved is requests to the external site, not database rows.
    """
    return {row[0] for row in (await session.execute(select(Update.news_id).where(Update.lang == lang))).all()}
