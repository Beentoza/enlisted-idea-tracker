from sqlalchemy import update, select
from database.models.AuthorMonth import AuthorMonth
from datetime import datetime, timezone
from helpers.logger import internal_logger as logger



def get_initial_giant(session):
    logger.debug("Called function")
    """Getting first big"""
    stmt = (select(AuthorMonth.id,
                   AuthorMonth.author_id,
                   AuthorMonth.year_month,
                   AuthorMonth.tokens_input,
                   AuthorMonth.tokens_output)
            .order_by(AuthorMonth.tokens_input.desc())
            .where(
    AuthorMonth.model.is_(None),
    AuthorMonth.retries == 0,
    AuthorMonth.status.is_(None),
    AuthorMonth.tokens_input >= 13_000,
    AuthorMonth.tokens_input < 220000,
    AuthorMonth.tokens_output<60000)
    .limit(1)
    .with_for_update(skip_locked=True))
    result = session.execute(stmt)
    status = result.first()
    return status


def get_small_for_gemini(session):
    logger.debug("Called function")
    """Getting first small for gemini"""
    stmt = (select(AuthorMonth.id, AuthorMonth.author_id, AuthorMonth.year_month, AuthorMonth.tokens_input, AuthorMonth.tokens_output)
            .order_by(AuthorMonth.tokens_input.desc())
            .where(
    AuthorMonth.model.is_(None),
    AuthorMonth.retries == 0,
    AuthorMonth.status.is_(None),
    AuthorMonth.tokens_input < 13000)
    .limit(1)
    .with_for_update(skip_locked=True))
    result = session.execute(stmt)
    status = result.first()
    return status

def get_small_for_gemma(session):
    logger.debug("Called function")
    """Getting first small for gemma"""
    stmt = (select(AuthorMonth.id, AuthorMonth.author_id, AuthorMonth.year_month, AuthorMonth.tokens_input, AuthorMonth.tokens_output)
            .order_by(AuthorMonth.tokens_input.asc())
            .where(
    AuthorMonth.model.is_(None),
    AuthorMonth.retries == 0,
    AuthorMonth.status.is_(None),
    AuthorMonth.tokens_input < 13000)
    .limit(1)
    .with_for_update(skip_locked=True))
    result = session.execute(stmt)
    status = result.first()
    return status


def update_cell(session, cell_id, model):
    logger.debug("Called function")
    session.execute(
        update(AuthorMonth)
        .where(AuthorMonth.id == cell_id)
        .values(model=model, created_at=datetime.now(timezone.utc))
    )
    session.commit()

def get_remains_cell_for_gemini(session, tokens_input, tokens_output):
    logger.debug("Called function")
    result = session.execute(
        select(AuthorMonth.id, AuthorMonth.author_id, AuthorMonth.year_month, AuthorMonth.tokens_input, AuthorMonth.tokens_output)
        .where(AuthorMonth.tokens_input <= tokens_input,
               AuthorMonth.tokens_output <= tokens_output,
               AuthorMonth.model.is_(None),
               AuthorMonth.retries == 0,
               AuthorMonth.status.is_(None))
        .order_by((AuthorMonth.tokens_input/ AuthorMonth.tokens_output).desc())
        .limit(1)
        .with_for_update(skip_locked=True))
    status = result.first()
    return status


def get_remains_cell_for_gemma(session, tokens_input, tokens_output):
    logger.debug("Called function")
    result = session.execute(
        select(AuthorMonth.id, AuthorMonth.author_id, AuthorMonth.year_month, AuthorMonth.tokens_input, AuthorMonth.tokens_output)
        .where(AuthorMonth.tokens_input <= tokens_input,
               AuthorMonth.tokens_output <= tokens_output,
               AuthorMonth.model.is_(None),
               AuthorMonth.retries == 0,
               AuthorMonth.status.is_(None))
        .order_by((AuthorMonth.tokens_input/ AuthorMonth.tokens_output).asc())
        .limit(1)
        .with_for_update(skip_locked=True))
    status = result.first()
    return status


"""SETTERS"""


def cell_failed_status(session, cell_id):
    result = session.execute(
        update(AuthorMonth)
    .values(status=False, retries=AuthorMonth.retries+1)
    .where(AuthorMonth.id==cell_id))
    status = result.rowcount
    return status

def release_cell(session, cell_id):
    """Снять застолбление: вернуть ячейку в ОСНОВНОЙ пул нетронутой (model=NULL,
    status/retries не меняем). Для OpenRouter-полосы: пул был занят/оборвался —
    ячейка не плохая, её без штрафа заберёт прямая Gemma. Не путать с
    cell_failed_status (тот бьёт retries+1 и уводит в retry-пул)."""
    result = session.execute(
        update(AuthorMonth)
        .values(model=None)
        .where(AuthorMonth.id == cell_id))
    return result.rowcount

def cell_success_status(session, cell_id, summary=None, themes=None):
    result = session.execute(
        update(AuthorMonth)
    .values(status=True, summary=summary, themes=themes)
    .where(AuthorMonth.id==cell_id))
    status = result.rowcount
    return status
