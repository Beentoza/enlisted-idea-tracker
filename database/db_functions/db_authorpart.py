"""Database layer for author_part (parts).

Ownership boundary (see the AuthorPart docstring)
    This module writes model/status/retries/themes/summary of author_part, the leaf.
    No function here touches author_month.

The lane is decided per cell, not per part
    A part goes to the SLM only if its whole cell fits in the SLM budget.
    The point is the reduce step, not cost: if parts of one cell were annotated
    by two different models, theme names would be merged into one summary from
    two different vocabularies. Deciding by part instead of by cell produces
    such mixed cells; deciding by cell avoids them at almost no cost.

Why EXISTS and not a window bool_or
    The lane predicate could be written as
        bool_or(...) OVER (PARTITION BY author_month_id)
    but such a SELECT cannot be taken FOR UPDATE: Postgres rejects it with
    "FOR UPDATE is not allowed with window functions". Claiming a part must be
    atomic, so FOR UPDATE is required and the window function has to go.
    EXISTS over the same table gives the same answer row for row and works
    with FOR UPDATE.
"""
from sqlalchemy import update, select, null, and_, exists
from datetime import datetime, timezone, timedelta

import constants
from database.models.AuthorPart import AuthorPart
from helpers.logger import internal_logger as logger


def _cell_over_slm(outer):
    """EXISTS predicate: "the cell of this part has a part that does not fit in the SLM".

    outer is the author_part alias the lane is computed for. The correlated
    subquery runs over the same table, so it needs a second alias.
    """
    sibling = AuthorPart.__table__.alias("sib")
    return exists(
        select(1).select_from(sibling).where(and_(
            sibling.c.author_month_id == outer.author_month_id,
            (sibling.c.tokens_output > constants.SLM_TOKENS_OUTPUT)
            | (sibling.c.tokens_input > constants.SLM_TOKENS_INPUT),
        ))
    )


# A free part: not claimed, not annotated, and retries not exhausted.
# status IS NOT TRUE rather than != True: comparing with NULL yields NULL, and
# a fresh part would drop out of the selection.
_FREE = (
    AuthorPart.model.is_(None),
    AuthorPart.status.is_not(True),
    AuthorPart.retries < constants.MAX_PART_RETRIES,
)

_COLS = (
    AuthorPart.id,
    AuthorPart.author_month_id,
    AuthorPart.part_no,
    AuthorPart.post_count,
    AuthorPart.tokens_input,
    AuthorPart.tokens_output,
)


# --------------------------------------------------------------------------
# GETTERS — selection and claiming
# --------------------------------------------------------------------------

async def get_initial_giant_part(session):
    """Seed for the LLM lane: the heaviest free part within its budget.

    The budget check is a strict "less than": a part exactly at the model's
    limit leaves no room for the prompt.
    """
    logger.debug("Called function")
    stmt = (select(*_COLS)
            .where(*_FREE,
                   AuthorPart.tokens_input < constants.LLM_TOKENS_INPUT,
                   AuthorPart.tokens_output < constants.LLM_TOKENS_OUTPUT)
            .order_by(AuthorPart.tokens_input.desc())
            .limit(1)
            .with_for_update(skip_locked=True))
    return (await session.execute(stmt)).first()


async def get_small_for_slm_part(session):
    """Seed for the SLM lane: the lightest free part whose whole cell fits.

    The predicate is per cell, see the module docstring. A budget check on the
    part itself is unnecessary and would be harmful: if the whole cell fits,
    every part of it fits, and an extra condition would mask a discrepancy.
    """
    logger.debug("Called function")
    stmt = (select(*_COLS)
            .where(*_FREE, ~_cell_over_slm(AuthorPart))
            .order_by(AuthorPart.tokens_input.asc())
            .limit(1)
            .with_for_update(skip_locked=True))
    return (await session.execute(stmt)).first()


async def get_remains_part_for_llm(session, tokens_input, tokens_output):
    """Top-up for the same request: a part that fits in the remaining budget.

    Called only while fewer than LLM_CELLS_PER_REQUEST parts are collected.
    With LLM_CELLS_PER_REQUEST=1 it is never called.
    """
    logger.debug("Called function")
    stmt = (select(*_COLS)
            .where(*_FREE,
                   AuthorPart.tokens_input <= tokens_input,
                   AuthorPart.tokens_output <= tokens_output)
            .order_by((AuthorPart.tokens_input / AuthorPart.tokens_output).desc())
            .limit(1)
            .with_for_update(skip_locked=True))
    return (await session.execute(stmt)).first()


async def get_remains_part_for_slm(session, tokens_input, tokens_output):
    """Top-up for the SLM. The per-cell lane rule holds here too.

    Without this condition the top-up would pull into an SLM request a part
    from a cell that does not fit in the SLM as a whole, which is exactly the
    mixed cell the predicate exists to prevent.
    """
    logger.debug("Called function")
    stmt = (select(*_COLS)
            .where(*_FREE,
                   ~_cell_over_slm(AuthorPart),
                   AuthorPart.tokens_input <= tokens_input,
                   AuthorPart.tokens_output <= tokens_output)
            .order_by((AuthorPart.tokens_input / AuthorPart.tokens_output).asc())
            .limit(1)
            .with_for_update(skip_locked=True))
    return (await session.execute(stmt)).first()


async def get_bugged_parts(session, timer):
    """Orphans: the part is claimed (model is set) but no status ever arrived.

    created_at is set by update_part at request time, so "stuck longer than
    timer minutes" is measured from the request.

    with_for_update(skip_locked=True): without it two sweepers pick the same
    list and both release it. That alone does not corrupt data, since
    release_part is idempotent. The danger is a sweeper racing a live runner.
    Without the lock there is a window between SELECT and UPDATE: a part is
    released, a runner claims it again right away, and a second sweeper holding
    a stale list removes the fresh claim, so one part is sent to the model twice.

    The lock closes that window: rows taken by one sweeper are skipped by the
    other, and a runner cannot claim a locked row (its selection is also
    FOR UPDATE, and an orphan does not satisfy model IS NULL anyway). Locks are
    held until the UnitOfWork commits, i.e. until release_part is done.
    """
    cutoff = datetime.now(timezone.utc) - timedelta(minutes=timer)
    rows = (await session.execute(
        select(AuthorPart.id)
        .where(AuthorPart.status.is_not(True),
               AuthorPart.model.is_not(None),
               AuthorPart.created_at < cutoff)
        .order_by(AuthorPart.id)
        .with_for_update(skip_locked=True)
    )).all()
    return rows


# --------------------------------------------------------------------------
# SETTERS
# --------------------------------------------------------------------------

async def update_part(session, part_id, model):
    """Claim a part: set model and the request time.

    created_at means "when the part was sent to the model", not "when the row
    was created". The sweeper uses it to detect stuck parts, so it must be set
    by the same UPDATE that sets model; otherwise there is a window in which
    the part is claimed but invisible to the sweeper.

    No session.commit() here; the UnitOfWork owner commits. Committing inside
    someone else's UnitOfWork would leave orphans: if the process dies in the
    middle of collecting a batch, the parts claimed so far stay claimed.
    """
    logger.debug("Called function")
    result = await session.execute(
        update(AuthorPart)
        .where(AuthorPart.id == part_id)
        .values(model=model, created_at=datetime.now(timezone.utc))
    )
    return result.rowcount


async def part_success_status(session, part_id, summary=None, themes=None):
    """The part came back whole (or lost less than the threshold)."""
    result = await session.execute(
        update(AuthorPart)
        .values(status=True, summary=summary, themes=themes)
        .where(AuthorPart.id == part_id))
    return result.rowcount


async def part_failed_status(session, part_id):
    """The part is rejected: remove the claim and increment retries.

    The part goes straight back to the pool; _FREE stops selecting it at
    MAX_PART_RETRIES.
    """
    result = await session.execute(
        update(AuthorPart)
        .values(status=False, model=None, created_at=None,
                retries=AuthorPart.retries + 1)
        .where(AuthorPart.id == part_id))
    return result.rowcount


async def release_part(session, part_id):
    """Return the part to the pool: remove the claim and everything the leaf wrote.

    themes=null(), not None. The column is JSONB, and SQLAlchemy JSON types by
    default (none_as_null=False) turn Python None into the JSON value 'null',
    not SQL NULL. Such a row has themes = 'null'::jsonb, `themes IS NULL` is
    false for it, and any "no themes" filter silently misses it.

    retries is left untouched on purpose: releasing is not undoing an attempt.
    The sweeper returns a part to the pool after a stuck request, and if it
    also reset the counter, a part with broken text would loop forever.
    """
    result = await session.execute(
        update(AuthorPart)
        .values(model=None, status=None, created_at=None,
                summary=None, themes=null())
        .where(AuthorPart.id == part_id))
    return result.rowcount
