from types import SimpleNamespace
from sqlalchemy import select
from database.models.Topics import Topic
import constants
from database.uow import UnitOfWork
from database.db_functions import db_suggestion
from helpers.logger import internal_logger as logger


async def cut_topic(model, *, session_local, flash=False):
    """Taking one free topic and staking it out with model + created_at.

    No gathering into a batch, unlike select_parts: one topic = one request.
    Because of that budgets are not spent along the way - they are just a
    ceiling for a single topic.

    Getter and update must stay in one UnitOfWork: the row is held by
    with_for_update(skip_locked=True) until the transaction ends, and that lock
    is the only thing keeping two workers off the same topic.
    """
    budget_input, budget_output, model_name = model
    async with UnitOfWork(session_local) as uow:
        topic = await db_suggestion.get_topic_for_cut(uow.session, budget_input, budget_output, flash=flash)
        if topic is None:
            return None
        await db_suggestion.update_topic(uow.session, topic.topic_id, model_name)
        claimed_at = await uow.session.scalar(select(Topic.cut_started_at).where(Topic.id == topic.topic_id))

    logger.info(f"{model_name}: took topic {topic.topic_id}, "
                f"{topic.tokens_input} in / {topic.tokens_output} out")
    return SimpleNamespace(**dict(topic._mapping), claimed_at=claimed_at)


async def body_by_topic(topic_id, *, session_local):
    """Getting the text of a staked out topic: title + body of the first post.

    Second request and not columns of cut_topic: that one holds the lock till
    the end of the staking transaction, and dragging two Text fields through it
    is what makes the shortest transaction of the run heavy.
    """
    async with UnitOfWork(session_local) as uow:
        row = await db_suggestion.get_topic_body(uow.session, topic_id)

    if row is None or row.cooked is None:
        logger.warning(f"topic {topic_id} was taken, but there's no first post for it")
        return None

    title, cooked, text_clean = row
    logger.debug(f"Got body for topic {topic_id}, {len(title) + len(cooked)} chars")
    return {"topic_id": topic_id, "title": title, "cooked": cooked, "text_clean": text_clean or ""}
