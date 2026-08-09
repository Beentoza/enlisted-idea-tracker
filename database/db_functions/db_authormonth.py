from sqlalchemy import update, select, null

import constants
from database.models.AuthorMonth import AuthorMonth
from datetime import datetime, timezone, timedelta
from helpers.logger import internal_logger as logger

def get_failed_cell(session):
    stmt = (select(AuthorMonth.id,
                   AuthorMonth.author_id,
                   AuthorMonth.year_month,
                   AuthorMonth.tokens_input,
                   AuthorMonth.tokens_output)
            .order_by(AuthorMonth.tokens_input.desc())
            .where(
    AuthorMonth.retries >= 1,
        AuthorMonth.retries < 5,
    AuthorMonth.status.is_(False),
    AuthorMonth.tokens_input < constants.GEMINI_TOKENS_INPUT,
    AuthorMonth.tokens_output < constants.GEMINI_TOKENS_OUTPUT)
    .limit(1)
    .with_for_update(skip_locked=True))
    result = session.execute(stmt)
    status = result.first()
    return status


def get_small_failed(session, tokens_input, tokens_output):
    logger.debug("Called function")
    result = session.execute(
        select(AuthorMonth.id, AuthorMonth.author_id, AuthorMonth.year_month, AuthorMonth.tokens_input,
               AuthorMonth.tokens_output)
        .where(AuthorMonth.tokens_input <= tokens_input,
               AuthorMonth.tokens_output <= tokens_output,
               AuthorMonth.retries >= 1,
               AuthorMonth.retries < 5,
               AuthorMonth.status.is_(False))
        .order_by((AuthorMonth.tokens_input / AuthorMonth.tokens_output).desc())
        .limit(1)
        .with_for_update(skip_locked=True))
    status = result.first()
    return status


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
    AuthorMonth.tokens_input < constants.GEMINI_TOKENS_INPUT,
    AuthorMonth.tokens_output < constants.GEMINI_TOKENS_OUTPUT)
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
    AuthorMonth.status.is_(None))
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
    AuthorMonth.tokens_input < 11376)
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
    """Забракованные ячейки помечаем, ставим статус False, чтобы потом их прогнать отдельно"""
    result = session.execute(
        update(AuthorMonth)
    .values(status=False, retries=AuthorMonth.retries+1)
    .where(AuthorMonth.id==cell_id))
    status = result.rowcount
    return status



def get_bugged_cells(session, timer):
    cutoff = datetime.now(timezone.utc) - timedelta(minutes=timer)
    rows = session.execute(
        select(AuthorMonth.id)
        .where(AuthorMonth.status.is_(None),
               AuthorMonth.model.is_not(None),
               AuthorMonth.created_at < cutoff)
        .order_by(AuthorMonth.year_month)
    ).all()

    return rows


def release_cell(session, cell_id):
    """Опускаем ячейку после тестового прогона"""
    result = session.execute(
        update(AuthorMonth)
        # themes=null(), а НЕ None: колонка JSONB, и у SQLAlchemy JSON-типы по
        # умолчанию (none_as_null=False) переводят питоновский None в JSON-значение
        # 'null', а не в SQL NULL. Проверено на базе: три ячейки, прошедшие через
        # release_cell, лежат с themes = 'null'::jsonb, и `themes IS NULL` для них
        # ложно — любой будущий фильтр «тем нет» их бы не увидел.
        .values(model=None, status=None, created_at=None, summary=None, themes=null())
        .where(AuthorMonth.id == cell_id))
    return result.rowcount

def cell_success_status(session, cell_id, summary=None, themes=None):
    """Помечаем успешную ячейку"""
    result = session.execute(
        update(AuthorMonth)
    .values(status=True, summary=summary, themes=themes)
    .where(AuthorMonth.id==cell_id))
    status = result.rowcount
    return status
