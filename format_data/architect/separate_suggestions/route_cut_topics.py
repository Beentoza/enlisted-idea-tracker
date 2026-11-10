from sqlalchemy import select
from database.models.Topics import Topic
from database.uow import UnitOfWork
from database.db_functions import db_suggestion
from helpers.logger import internal_logger as logger


async def _owns_claim(session, topic_id, claimed_at):
    # Serialize every result for this topic, including deletion of old rows.
    topic = (await session.execute(select(Topic).where(Topic.id == topic_id)
                            .with_for_update())).scalar_one()
    if topic.cut_status is True or (claimed_at is not None and
            (topic.cut_model is None or topic.cut_started_at != claimed_at)):
        logger.warning(f"topic {topic_id}: ignored stale cut result")
        return False
    return True


async def route_topic(topic_id: int, ideas: list[tuple[str, str | None]] | None,
                reason: str, dropped: int = 0, claimed_at=None, *, session_local, cut_late=False) -> None:
    """Deciding where the answer goes: ideas of a good one to suggestions, a bad
    one back to the pool with retries+1 and the reason written down.

    Not every bad answer comes here: MAX_TOKENS goes to mark_oversized instead,
    it closes the topic without a retry.

    None and an empty list are different answers, that's why the check is
    `is None`. None means broken json, empty list means the topic was parsed and
    holds no requests to devs - it closes with status=True and zero rows.

    Ideas and status go in one UnitOfWork: a topic closed with status=True but
    without its ideas is indistinguishable from a parsed empty one. num is put
    by cut_success from the order of the list.
    """
    if ideas is None:
        async with UnitOfWork(session_local) as uow:
            if not await _owns_claim(uow.session, topic_id, claimed_at):
                return
            await db_suggestion.cut_failed(uow.session, topic_id, reason)
        logger.info(f"topic {topic_id} marked failed: {reason}")
        return

    async with UnitOfWork(session_local) as uow:
        if not await _owns_claim(uow.session, topic_id, claimed_at):
            return
        rows = await db_suggestion.cut_success(uow.session, topic_id, ideas, dropped, cut_late=cut_late)

    if rows:
        logger.success(f"topic {topic_id}: wrote {rows} ideas")
    else:
        logger.info(f"topic {topic_id}: no requests to devs, closed empty")


async def mark_oversized(topic_id: int, claimed_at=None, *, session_local) -> None:
    """Closing the topic for good instead of sending it back for the same answer.

    Not the same as a failed answer in route_topic: MAX_TOKENS is about this
    topic and not about the channel, and at temperature 0 the retry breaks in
    the same place.
    """
    async with UnitOfWork(session_local) as uow:
        if not await _owns_claim(uow.session, topic_id, claimed_at):
            return
        await db_suggestion.cut_oversized(uow.session, topic_id)
    logger.error(f"topic {topic_id} closed as oversized, no retries left on purpose")


async def release_topic(topic_id: int, claimed_at=None, *, session_local) -> None:
    """Giving the topic back without spending an attempt on it.

    Not the same as a failed answer in route_topic: the model never answered, so there is
    nothing to blame the topic for. Used when the daily quota ends mid-run -
    otherwise the topic hangs staked out and waits for the sweeper.
    """
    async with UnitOfWork(session_local) as uow:
        if not await _owns_claim(uow.session, topic_id, claimed_at):
            return
        await db_suggestion.release_topic(uow.session, topic_id)
    logger.info(f"topic {topic_id} released back to the pool")
