"""Database layer for cutting topics into suggestions (Architect pipeline).

Claiming
    Two runners on one topic are kept apart not by the status value but by the
    lock: with_for_update(skip_locked=True) on selection plus UPDATE model in
    the same transaction (getter + update_topic inside one UnitOfWork). A
    second process skips the locked row, and once the lock is released the row
    already has model IS NOT NULL and is no longer selected.

Commit belongs to UnitOfWork
    Functions only execute (the contract of database/uow.py). Claiming and
    writing the result must each happen inside one UoW, otherwise a window
    opens between SELECT and UPDATE.
"""
from datetime import datetime, timezone, timedelta

from sqlalchemy import select, update, delete, func, exists, or_, desc, and_, insert
from sqlalchemy.dialects.postgresql import insert as pg_insert
import constants
from database.models.Topics import Topic
from database.models.Posts import Post
from database.models.Suggestions import Suggestion
from database.models.SuggestionPatchnote import SuggestionPatchnote
from database.models.SuggestionCandidates import SuggestionCandidate
from database.models.PatchNotes import PatchNote
from database.models.Updates import Update
from database.models.SuggestionTranslations import SuggestionTranslation
from helpers.logger import internal_logger as logger

# A free topic: not claimed, not cut yet, and retries not exhausted.
# status IS NOT TRUE rather than != True: comparing with NULL yields NULL, and
# a fresh topic would drop out of the selection. Same set as _FREE in db_authorpart.
_FREE = (
    or_(*(and_(Topic.forum == forum, Topic.category_id.in_(categories))
          for forum, categories in constants.SUG_CATS_BY_FORUM.items())),
    Topic.cut_model.is_(None),
    Topic.cut_status.is_not(True),
    Topic.cut_retries < constants.MAX_CUT_RETRIES,
)

_COLS = (
    Topic.id.label("topic_id"),
    Topic.forum,
    Topic.cut_tokens_input.label("tokens_input"),
    Topic.cut_tokens_output.label("tokens_output"),
)

_PENDING_PAIR = (
    SuggestionCandidate.ce_score >= constants.SCORE_JUDGE_MIN,
    ~exists().where(SuggestionPatchnote.suggestion_id == SuggestionCandidate.suggestion_id,
                    SuggestionPatchnote.patchnote_id == SuggestionCandidate.patchnote_id),
)

_JUDGE_FREE = (
    or_(Suggestion.judge_model.is_(None), Suggestion.judge_status.is_not(None)),
    Suggestion.judge_retries < constants.MAX_JUDGE_RETRIES,
    select(SuggestionCandidate.id)
    .join(PatchNote, PatchNote.id == SuggestionCandidate.patchnote_id)
    .join(Update, Update.id == PatchNote.update_id)
    .where(SuggestionCandidate.suggestion_id == Suggestion.id, Update.lang == Topic.forum, *_PENDING_PAIR)
    .correlate(Suggestion, Topic).exists(),
    ~select(SuggestionCandidate.id)
    .join(PatchNote, PatchNote.id == SuggestionCandidate.patchnote_id)
    .join(Update, Update.id == PatchNote.update_id)
    .where(SuggestionCandidate.suggestion_id == Suggestion.id, Update.lang == Topic.forum,
           SuggestionCandidate.ce_score.is_(None))
    .correlate(Suggestion, Topic).exists(),
)


# --------------------------------------------------------------------------
# GETTERS — selection and claiming
# --------------------------------------------------------------------------

async def get_topic_for_cut(session, tokens_input, tokens_output, *, flash=False):
    """A free topic that fits in the model budget. One topic = one request.

    There is no top-up, and there should not be: a batch puts the answers for
    several topics into one JSON, and truncation at the output limit would cut
    off the tail, i.e. topics the model has already processed.

    ORDER BY topic_id, not by weight: there are no lanes here (everything is
    cut by one model), and a stable order makes the run reproducible.

    Strict "less than", like get_initial_giant_part: a topic exactly at the
    limit leaves no room for the prompt.

    Returns (topic_id, tokens_input, tokens_output), or None if no free topics
    remain. The topic body is not returned here: posts live in posts and are
    gathered separately, along the same boundary that separates collect_posts
    from select_parts.
    """
    logger.debug("Called function")
    needs_flash = or_(
        Topic.cut_retries >= constants.CUT_GEMMA_MAX_RETRIES,
        Topic.cut_tokens_input >= constants.CUT_TOKENS_INPUT,
        Topic.cut_tokens_output >= constants.CUT_TOKENS_OUTPUT,
        Topic.cut_fail_reason == "max_tokens",
    )
    lane = needs_flash if flash else and_(
        Topic.cut_retries < constants.CUT_GEMMA_MAX_RETRIES,
        or_(Topic.cut_fail_reason.is_(None), Topic.cut_fail_reason != "max_tokens"),
    )
    budget = (and_(Topic.cut_tokens_input.is_not(None), Topic.cut_tokens_output.is_not(None))
              if flash else and_(Topic.cut_tokens_input < tokens_input,
                                 Topic.cut_tokens_output < tokens_output))
    stmt = (select(*_COLS)
            .where(*_FREE, lane, budget)
            .order_by(Topic.topic_id)
            .limit(1)
            .with_for_update(skip_locked=True))
    return (await session.execute(stmt)).first()


async def get_topic_body(session, topic_id):
    """Body of the claimed topic: the title and first post, i.e. what goes to the model.

    A separate query, not extra columns in get_topic_for_cut: that selection
    holds a lock until the claiming transaction ends, and with several workers
    it has to stay light, so there is no point carrying two Text fields in it.

    The _FREE predicates are not repeated here: the caller has already claimed
    the topic, so they would no longer match it.
    """
    logger.debug("Called function")
    stmt = (select(Topic.title, Post.cooked, Post.text_clean)
            .join(Post, Post.topic_id == Topic.id)
            .where(Topic.id == topic_id, Post.post_number == 1)
            .order_by(Post.forum_post_id)
            .limit(1))
    return (await session.execute(stmt)).first()


async def get_bugged_topics(session, timer):
    """Orphans: the topic is claimed (cut_model is set) but no status ever arrived.

    Same predicate as get_bugged_parts. cut_started_at is set by update_topic
    at request time, so "stuck longer than timer minutes" is measured from the
    request.

    with_for_update(skip_locked=True) guards against a race between the
    sweeper and a live runner: without the lock there is a window between
    SELECT and UPDATE in which a topic is released, a runner claims it again
    right away, and a second sweeper with a stale list removes the fresh
    claim, so one topic is sent to the model twice.
    """
    logger.debug("Called function")
    cutoff = datetime.now(timezone.utc) - timedelta(minutes=timer)
    rows = (await session.execute(
        select(Topic.id.label("topic_id"))
        .where(Topic.cut_status.is_not(True),
               Topic.cut_model.is_not(None),
               Topic.cut_started_at < cutoff)
        .order_by(Topic.topic_id)
        .with_for_update(skip_locked=True)
    )).all()
    return rows


async def get_topics_without_budget(session):
    logger.debug("Called function")
    first_post = (select(Post.cooked, Post.text_clean)
                  .where(Post.topic_id == Topic.id, Post.post_number == 1)
                  .order_by(Post.forum_post_id)
                  .limit(1)
                  .lateral())
    stmt = (select(Topic.id.label("topic_id"), Topic.forum, Topic.title, first_post.c.cooked, first_post.c.text_clean)
            .join(first_post, first_post.c.cooked.is_not(None))
            .where(or_(*(and_(Topic.forum == forum, Topic.category_id.in_(categories))
                         for forum, categories in constants.SUG_CATS_BY_FORUM.items())),
                   Topic.title.is_not(None),
                   Topic.cut_tokens_input.is_(None))
            .order_by(Topic.topic_id))
    return (await session.execute(stmt)).all()


# --------------------------------------------------------------------------
# SETTERS
# --------------------------------------------------------------------------

async def set_cut_budgets(session, rows):
    logger.debug("Called function")
    values = [{"id": row["topic_id"],
               **{key: value for key, value in row.items() if key != "topic_id"}}
              for row in rows]
    await session.execute(update(Topic), values)
    return len(rows)


async def update_topic(session, topic_id, model):
    """Claim a topic: set cut_model and the request time.

    cut_started_at is "when the topic was sent to the model". The sweeper uses
    it to detect stuck topics, so it must be set by the same UPDATE that sets
    cut_model; otherwise there is a window in which the topic is claimed but
    invisible to the sweeper.
    """
    logger.debug("Called function")
    result = await session.execute(
        update(Topic)
        .where(Topic.id == topic_id)
        .values(cut_model=model, cut_started_at=datetime.now(timezone.utc))
    )
    return result.rowcount


async def cut_success(session, topic_id, ideas, dropped=0, *, cut_late=False):
    """The topic is cut: write the suggestions and close it with status=True.

    ideas is a sequence of (suggestion, anchor) pairs in the order of the
    model's answer. num is assigned here, 1..N, so numbering is done once for
    the whole pass rather than by each caller.

    An empty list is a valid outcome, not a failure. A "no suggestions" answer
    means the topic was processed and contains no requests: zero rows,
    status=True.

    The DELETE before the insert is not overcaution. When a topic is cut again
    (the sweeper returned it to the pool, second pass), old rows would remain
    and the insert would hit uq_suggestions_topic_num. Delete and insert run in
    one transaction, so no empty gap is visible from outside.

    Returns the number of suggestions written.
    """
    logger.debug("Called function")
    await session.execute(delete(Suggestion).where(Suggestion.topic_id == topic_id))
    result = await session.execute(
        select(Topic.created_at)
        .where(Topic.id==topic_id))
    created_at = result.scalar()


    rows = [
        {"topic_id": topic_id, "num": num, "suggestion": suggestion, "anchor": anchor,
         "last_checked_at": created_at, "cut_late": cut_late}
        for num, (suggestion, anchor) in enumerate(ideas, start=1)
    ]
    if rows:
        await session.execute(Suggestion.__table__.insert(), rows)

    await session.execute(
        update(Topic)
        .where(Topic.id == topic_id)
        .values(cut_status=True, cut_fail_reason=None, cut_dropped_ideas=dropped)
    )
    return len(rows)


async def cut_failed(session, topic_id, reason):
    """The topic is rejected: remove the claim and increment the retry counter.

    cut_model and cut_started_at are reset, so the topic goes straight back to
    the pool and the same runner picks it up; no separate retry pass is
    needed. It stops at constants.MAX_CUT_RETRIES inside _FREE.

    suggestions rows are deliberately left alone. A failure can be partial
    (the model returned some suggestions and was cut off), and deciding
    whether to erase what was written is the caller's job, not the status
    setter's.

    Returns rowcount: 0 means there is no topic with this id.
    """
    logger.debug("Called function")
    result = await session.execute(
        update(Topic)
        .where(Topic.id == topic_id)
        .values(cut_status=False, cut_model=None, cut_started_at=None,
                cut_retries=Topic.cut_retries + 1, cut_fail_reason=reason)
    )
    return result.rowcount


async def cut_oversized(session, topic_id):
    """The answer did not fit in the output limit: close the topic without retries.

    That is the difference from cut_failed. Network errors and 429 are worth
    retrying, they are about the channel, not the topic; MAX_TOKENS is about
    the topic itself, and a retry at temperature=0 hits the same cutoff.

    Retries are burned at once (retries = MAX_CUT_RETRIES), because only _FREE
    takes a topic out of the pool, and it looks at retries and model. Why the
    topic was taken out is visible in fail_reason; otherwise it would be
    indistinguishable from one that failed every attempt.
    """
    logger.debug("Called function")
    result = await session.execute(
        update(Topic)
        .where(Topic.id == topic_id)
        .values(cut_status=False, cut_model=None, cut_started_at=None,
                cut_retries=constants.MAX_CUT_RETRIES, cut_fail_reason="max_tokens")
    )
    return result.rowcount


async def release_topic(session, topic_id):
    """Return the topic to the pool: remove the claim without setting a status.

    retries is left untouched on purpose: releasing is not undoing an attempt.
    The sweeper returns a topic to the pool after a stuck request, and if it
    also reset the counter, a topic with broken text would loop forever.

    Suggestions are not deleted: a stuck request wrote nothing, and if the
    topic comes back after a partial write, the old rows are removed by the
    DELETE in cut_success on the next successful pass.
    """
    logger.debug("Called function")
    result = await session.execute(
        update(Topic)
        .where(Topic.id == topic_id)
        .values(cut_model=None, cut_status=None, cut_started_at=None)
    )
    return result.rowcount


async def get_unembedded(session, limit):
    logger.debug("Called function")
    stmt = (select(Suggestion.id, Suggestion.suggestion)
            .where(Suggestion.embedding.is_(None))
            .order_by(Suggestion.id)
            .limit(limit))
    return (await session.execute(stmt)).all()


async def set_embeddings(session, rows):
    logger.debug("Called function")
    await session.execute(update(Suggestion), rows)
    return len(rows)


async def get_suggestion_for_judge(session, lang):
    logger.debug("Called function")
    stmt = (select(Suggestion.id, Suggestion.topic_id, Suggestion.suggestion)
            .join(Topic, Topic.id == Suggestion.topic_id)
            .where(*_JUDGE_FREE, Topic.forum==lang)
            .order_by(Suggestion.id)
            .limit(1)
            .with_for_update(skip_locked=True))
    return (await session.execute(stmt)).first()


async def get_judge_candidates(session, suggestion_id, lang):
    logger.debug("Called function")
    stmt = (select(PatchNote.id, PatchNote.type, PatchNote.scope, PatchNote.proof,
                   PatchNote.patchnote, Update.published_at)
            .join(SuggestionCandidate, SuggestionCandidate.patchnote_id == PatchNote.id)
            .join(Update, Update.id == PatchNote.update_id)
            .where(SuggestionCandidate.suggestion_id == suggestion_id, Update.lang == lang, *_PENDING_PAIR)
            .order_by(SuggestionCandidate.ce_score.desc(), PatchNote.id)
            .limit(constants.JUDGE_BATCH_SIZE))
    return (await session.execute(stmt)).all()


async def update_suggestion_judge(session, suggestion_id, model):
    """Marking row as taken, so others AI will not take it"""
    logger.debug("Called function")
    result = await session.execute(
        update(Suggestion)
        .where(Suggestion.id == suggestion_id)
        .values(judge_model=model, judge_status=None, judge_created_at=datetime.now(timezone.utc))
    )
    return result.rowcount


async def judge_success(session, suggestion_id, verdicts, missing=0):
    logger.debug("Called function")
    rows = [
        {"suggestion_id": suggestion_id, "patchnote_id": patchnote_id,
         "relation": relation, "scope": scope, "judge_expl": judge_expl}
        for patchnote_id, relation, scope, judge_expl in verdicts
    ]
    if rows:
        await session.execute(SuggestionPatchnote.__table__.insert(), rows)

    await session.execute(
        update(Suggestion)
        .where(Suggestion.id == suggestion_id)
        .values(judge_status=True,
                judge_retries=Suggestion.judge_retries + (1 if missing else 0),
                judge_fail_reason="missing_verdicts" if missing else None)
    )
    return len(rows)


async def judge_failed(session, suggestion_id, reason):
    logger.debug("Called function")
    result = await session.execute(
        update(Suggestion)
        .where(Suggestion.id == suggestion_id)
        .values(judge_status=False, judge_model=None, judge_created_at=None,
                judge_retries=Suggestion.judge_retries + 1, judge_fail_reason=reason)
    )
    return result.rowcount


async def release_suggestion_judge(session, suggestion_id):
    logger.debug("Called function")
    result = await session.execute(
        update(Suggestion)
        .where(Suggestion.id == suggestion_id)
        .values(judge_model=None, judge_status=None, judge_created_at=None)
    )
    return result.rowcount


async def get_bugged_judges(session, timer):
    logger.debug("Called function")
    cutoff = datetime.now(timezone.utc) - timedelta(minutes=timer)
    rows = (await session.execute(
        select(Suggestion.id)
        .where(Suggestion.judge_status.is_not(True),
               Suggestion.judge_model.is_not(None),
               Suggestion.judge_created_at < cutoff)
        .order_by(Suggestion.id)
        .with_for_update(skip_locked=True)
    )).all()
    return rows

async def get_suggestions_data(session, limit):
    result = await session.execute(
        select(Suggestion.id, Suggestion.suggestion, Suggestion.embedding_i8.label("embedding"),
               Suggestion.last_checked_at)
        .where(Suggestion.embedding.is_not(None),
               Suggestion.last_checked_at < select(
                func.max(Update.published_at))
                .join(PatchNote, Update.id == PatchNote.update_id)
                .scalar_subquery())
        .limit(limit))

    return result.all()

async def update_suggestions_check_time(session, ids):
    await session.execute(
        update(Suggestion)
        .where(Suggestion.id.in_(ids))
        .values(last_checked_at=datetime.now(timezone.utc))
    )

async def get_suggestions_for_matching(session, until=None, lang="ru"):
    stmt = (
        select(Suggestion.id, Suggestion.suggestion, Suggestion.embedding_i8.label("embedding"),
               Topic.created_at)
        .join(Topic, Topic.id==Suggestion.topic_id)
        .where(Suggestion.embedding.is_not(None), Topic.forum == lang)
        .order_by(Suggestion.id)
    )
    if until is not None:
        stmt = stmt.where(Topic.created_at < until)
    result = await session.execute(stmt)
    return result.all()

async def get_late_suggestions_for_matching(session, lang="ru"):
    stmt = (
        select(Suggestion.id, Suggestion.suggestion, Suggestion.embedding_i8.label("embedding"),
               Suggestion.qwen_embedding_i8.label("qwen_embedding"), Topic.created_at)
        .join(Topic, Topic.id == Suggestion.topic_id)
        .where(Topic.forum == lang, Suggestion.cut_late.is_(True), Suggestion.embedding.is_not(None),
               Suggestion.qwen_embedding.is_not(None))
        .order_by(Suggestion.id)
    )
    return (await session.execute(stmt)).all()


async def mark_late_suggestions_checked(session, ids):
    await session.execute(
        update(Suggestion)
        .where(Suggestion.id.in_(ids), Suggestion.cut_late.is_(True))
        .values(cut_late=False)
    )


async def get_last_data_checked_suggestion(session, lang="ru"):
    """Return the earliest unfinished suggestion topic, or the latest topic date.

    The caller supplies a REPEATABLE READ transaction so both queries use
    the same snapshot. Topics with exhausted cut retries do not block cutting.
    """
    stmt = (
        select(Topic.created_at)
        .where(
            Topic.forum == lang,
            Topic.category_id.in_(constants.SUG_CATS_BY_FORUM[lang]),
            or_(
                # Not cut yet, with attempts remaining.
                and_(Topic.cut_status.is_not(True),
                     Topic.cut_retries < constants.CUT_GEMMA_MAX_RETRIES),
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
            .where(Topic.forum == lang,
                   Topic.category_id.in_(constants.SUG_CATS_BY_FORUM[lang]))
            .order_by(Topic.created_at.desc())
            .limit(1)
        )
        data = (await session.execute(stmt)).scalar()
    return data

async def get_ru_to_en_suggestions(session, limit, last_seen_id):
    subq = (select(SuggestionTranslation)
            .where(Suggestion.id==SuggestionTranslation.suggestion_id).exists())
    stmt = (select(Suggestion.id, Suggestion.suggestion)
            .join(Topic, Topic.id == Suggestion.topic_id)
            .where(~subq, Topic.forum=='ru', Suggestion.id > last_seen_id)
            .order_by(Suggestion.id)
            .limit(limit))
    result = await session.execute(stmt)
    return result.all()


async def set_ru_to_en_translations(session, rows):
    if rows:
        stmt = pg_insert(SuggestionTranslation).values(rows)
        do_nothing_stmt = stmt.on_conflict_do_nothing(index_elements=["suggestion_id", "language"])
        await session.execute(do_nothing_stmt)

