from sqlalchemy import and_, exists, or_, select

from constants.cut import MAX_CUT_RETRIES, SUG_CATS
from database.models.Suggestions import Suggestion
from database.models.Topics import Topic


async def get_last_data_checked_suggestion(session):
    """Return the earliest unfinished suggestion topic, or the latest topic date.

    The caller supplies a REPEATABLE READ transaction so both queries use
    the same snapshot. Topics with exhausted cut retries do not block cutting.
    """
    stmt = (
        select(Topic.created_at)
        .where(
            Topic.forum == "ru",
            Topic.category_id.in_(SUG_CATS),
            or_(
                # Not cut yet, with attempts remaining.
                and_(Topic.cut_status.is_not(True),
                     Topic.cut_retries < MAX_CUT_RETRIES),
                exists().where(
                    Suggestion.topic_id == Topic.id,
                    or_(
                        Suggestion.embedding.is_(None),
                        Suggestion.qwen_embedding.is_(None),
                    ),
                ),
            ),
        )
        .order_by(Topic.created_at.asc())
        .limit(1)
    )
    data = (await session.execute(stmt)).scalar()
    if data is None:
        stmt = (
            select(Topic.created_at)
            .where(Topic.forum == "ru", Topic.category_id.in_(SUG_CATS))
            .order_by(Topic.created_at.desc())
            .limit(1)
        )
        data = (await session.execute(stmt)).scalar()
    return data
