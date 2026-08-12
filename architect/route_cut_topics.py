from database.uow import UnitOfWork
from database.db_functions import db_suggestion
from helpers.logger import internal_logger as logger


def route_topic(topic_id: int, ideas: list[tuple[str, str | None]] | None) -> None:
    """Deciding where the answer goes: ideas of a good one to suggestions, a bad
    one back to the pool with retries+1.

    None and an EMPTY LIST are different answers, that's why the check is
    `is None`. None means broken json, empty list means the topic was parsed and
    holds no requests to devs - it closes with status=True and zero rows, and
    only cut_topics can tell it from a topic nobody has taken yet.

    Ideas and status go in ONE UnitOfWork: a topic closed with status=True but
    without its ideas is indistinguishable from a parsed empty one. num is put
    by cut_success from the order of the list.
    """
    if ideas is None:
        with UnitOfWork() as uow:
            db_suggestion.cut_failed(uow.session, topic_id)
        logger.info(f"topic {topic_id} marked failed")
        return

    with UnitOfWork() as uow:
        rows = db_suggestion.cut_success(uow.session, topic_id, ideas)

    if rows:
        logger.success(f"topic {topic_id}: wrote {rows} ideas")
    else:
        logger.info(f"topic {topic_id}: no requests to devs, closed empty")


def release_topic(topic_id: int) -> None:
    """Giving the topic back without spending an attempt on it.

    Not the same as mark_failed_topic: the model never answered, so there is
    nothing to blame the topic for. Used when the daily quota ends mid-run -
    otherwise the topic hangs staked out and waits for the sweeper.
    """
    with UnitOfWork() as uow:
        db_suggestion.release_topic(uow.session, topic_id)
    logger.info(f"topic {topic_id} released back to the pool")
