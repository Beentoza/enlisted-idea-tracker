from database.uow import UnitOfWork
from database.db_functions import db_suggestion, db_topic
from helpers.logger import internal_logger as logger


def take_suggestion(model):
    """Taking ONE free suggestion and staking it out with model + created_at.

    Getter and update stay in ONE UnitOfWork: the row is held by
    with_for_update(skip_locked=True) until the transaction ends, and that
    lock is the only thing keeping two workers off the same suggestion.
    """
    with UnitOfWork() as uow:
        suggestion = db_suggestion.get_suggestion_for_judge(uow.session)
        if suggestion is None:
            return None
        db_suggestion.update_suggestion_judge(uow.session, suggestion.id, model)

    logger.info(f"{model}: took suggestion {suggestion.id}, "
               f"{len(suggestion.judge_candidate_ids)} candidates")
    return suggestion


def topic_context(topic_id):
    with UnitOfWork() as uow:
        row = db_topic.get_title_created(uow.session, topic_id)

    if row is None:
        return None
    title, created_at = row
    return {"topic_title": title, "created_at": created_at.isoformat()}


def candidates_by_ids(candidate_ids):
    with UnitOfWork() as uow:
        rows = db_suggestion.get_judge_candidates(uow.session, candidate_ids)

    return [
        {"id": r.id, "type": r.type, "scope": r.scope, "proof": r.proof,
         "patchnote": r.patchnote, "published_at": r.published_at.isoformat()}
        for r in rows
    ]
