from database.uow import UnitOfWork
from database.db_functions import db_suggestion, db_topic
from helpers.logger import internal_logger as logger


async def take_suggestion(model, *, session_local):
    """Taking one free suggestion and staking it out with model + created_at.

    Getter and update stay in one UnitOfWork: the row is held by
    with_for_update(skip_locked=True) until the transaction ends, and that
    lock is the only thing keeping two workers off the same suggestion.
    """
    async with UnitOfWork(session_local) as uow:
        suggestion = await db_suggestion.get_suggestion_for_judge(uow.session)
        if suggestion is None:
            return None
        await db_suggestion.update_suggestion_judge(uow.session, suggestion.id, model)

    logger.info(f"{model}: took suggestion {suggestion.id}")
    return suggestion


async def topic_context(topic_id, *, session_local):
    async with UnitOfWork(session_local) as uow:
        row = await db_topic.get_title_created(uow.session, topic_id)

    if row is None:
        return None
    title, created_at = row
    return {"topic_title": title, "created_at": created_at.isoformat()}


async def pending_candidates(suggestion_id, *, session_local):
    async with UnitOfWork(session_local) as uow:
        rows = await db_suggestion.get_judge_candidates(uow.session, suggestion_id)

    return [
        {"id": r.id, "type": r.type, "scope": r.scope, "proof": r.proof,
         "patchnote": r.patchnote, "published_at": r.published_at.isoformat()}
        for r in rows
    ]
