from database.uow import UnitOfWork
from database.db_functions import db_suggestion
from helpers.logger import internal_logger as logger


async def route_judge(suggestion_id: int, verdicts: list[tuple[int, str, str, str]] | None, reason: str,
                missing: int = 0, *, session_local) -> None:
    """Deciding where the answer goes: verdicts to suggestion_patchnote, a
    broken answer back to the pool with retries+1 and the reason written down.

    None means every candidate lost its verdict along the way (broken json,
    a failed request, or nothing survived validation) - the
    whole suggestion goes to retry, matching route_topic's `is None` check.
    """
    if verdicts is None:
        async with UnitOfWork(session_local) as uow:
            await db_suggestion.judge_failed(uow.session, suggestion_id, reason)
        logger.info(f"suggestion {suggestion_id} marked failed: {reason}")
        return

    async with UnitOfWork(session_local) as uow:
        rows = await db_suggestion.judge_success(uow.session, suggestion_id, verdicts, missing)
    logger.success(f"suggestion {suggestion_id}: wrote {rows} verdicts, {missing} missing")


async def release_suggestion(suggestion_id: int, *, session_local) -> None:
    """Giving the suggestion back without spending an attempt on it - used
    when the daily quota ends mid-run."""
    async with UnitOfWork(session_local) as uow:
        await db_suggestion.release_suggestion_judge(uow.session, suggestion_id)
    logger.info(f"suggestion {suggestion_id} released back to the pool")
