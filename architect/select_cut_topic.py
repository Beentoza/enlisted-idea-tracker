import constants
from database.uow import UnitOfWork
from database.db_functions import db_suggestion
from helpers.logger import internal_logger as logger


def cut_topic(model):
    """Taking ONE free topic and staking it out with model + created_at.

    No gathering into a batch, unlike select_parts: one topic = one request
    (§0.3). Because of that budgets are not spent along the way - they are just
    a ceiling for a single topic.

    Getter and update must stay in ONE UnitOfWork: the row is held by
    with_for_update(skip_locked=True) until the transaction ends, and that lock
    is the only thing keeping two workers off the same topic.
    """
    budget_input, budget_output, model_name = model
    with UnitOfWork() as uow:
        topic = db_suggestion.get_topic_for_cut(uow.session, budget_input, budget_output)
        if topic is None:
            return None
        db_suggestion.update_topic(uow.session, topic.topic_id, model_name)

    logger.info(f"{model_name}: took topic {topic.topic_id}, "
                f"{topic.tokens_input} in / {topic.tokens_output} out")
    return topic


def body_by_topic(topic_id):
    """Getting the text of a staked out topic: title + body of the first post.

    Second request and not columns of cut_topic: that one holds the lock till
    the end of the staking transaction, and dragging two Text fields through it
    is what makes the shortest transaction of the run heavy.

    The row is a copy made by pre_run, so recrawl of the forum can't move it
    under a running request.
    """
    with UnitOfWork() as uow:
        row = db_suggestion.get_topic_body(uow.session, topic_id)

    if row is None: # both columns are NOT NULL, so only a missing row gets here
        logger.warning(f"topic {topic_id} was taken, but there's no row for it")
        return None

    title, text_clean = row
    logger.debug(f"Got body for topic {topic_id}, {len(title) + len(text_clean)} chars")
    return {"topic_id": topic_id, "title": title, "text_clean": text_clean}
