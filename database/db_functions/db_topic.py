from sqlalchemy import select, update
from sqlalchemy.dialects.postgresql import insert

from database.models.Topics import Topic
from helpers.logger import internal_logger as logger


def add_topic(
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
):
    """Кладёт/обновляет тему в ПЕРЕДАННУЮ сессию через PG UPSERT (ON CONFLICT).
    Только execute — commit/rollback за UnitOfWork (тот же контракт, что add_user).

    ON CONFLICT (topic_id) DO UPDATE: перекраул НЕ падает на PK, а освежает
    заголовок/метрики/статус. Слепой insert + перехват IntegrityError не годится —
    первая дубль-ошибка рвёт всю транзакцию страницы; UPSERT ошибку не бросает.
    """
    values = dict(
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
    stmt = insert(Topic).values(topic_id=topic_id, **values).on_conflict_do_update(
        index_elements=["topic_id"],   # PK темы
        set_=values,                   # topic_id в set_ не попадает
    )
    session.execute(stmt)
    logger.debug(f"Upserted topic {topic_id}: {title}")


def get_title_created(session, topic_id):
    logger.debug("Called function")
    return session.execute(
        select(Topic.title, Topic.created_at).where(Topic.topic_id == topic_id)
    ).first()


def get_topics_missing_highest_post_number(session):
    """(topic_id, slug) тех тем, где highest_post_number ещё не забэкфиллен —
    для backfill_highest_post_number.py. Только select, транзакцией владеет UnitOfWork.
    """
    return session.execute(
        select(Topic.topic_id, Topic.slug).where(Topic.highest_post_number.is_(None))
    ).all()


def update_topic_highest_post_number(session, topic_id, highest_post_number):
    """Точечный UPDATE одного поля по форумному topic_id. Только execute —
    commit/rollback за UnitOfWork.
    """
    session.execute(
        update(Topic)
        .where(Topic.topic_id == topic_id)
        .values(highest_post_number=highest_post_number)
    )


def get_last_posted(session, topic_ids):
    logger.debug("Called function")
    rows = session.execute(
        select(Topic.topic_id, Topic.last_posted_at).where(Topic.topic_id.in_(topic_ids))
    ).all()
    return dict(rows)
