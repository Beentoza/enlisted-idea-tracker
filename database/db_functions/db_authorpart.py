"""Слой БД для author_part — зеркало db_authormonth, но на ЧАСТЯХ.

ГРАНИЦА ВЛАДЕНИЯ (нарушать нельзя, см. докстринг AuthorPart)
    Здесь пишется model/status/retries/themes/summary у author_part — это ЛИСТ.
    Одноимённые колонки author_month пишет REDUCE, и ни одна функция этого
    модуля к author_month не прикасается. Двух владельцев у одной колонки нет.

ПОЛОСА СЧИТАЕТСЯ ПО ЯЧЕЙКЕ, НЕ ПО ЧАСТИ
    Часть уходит Гемме, только если в бюджет Геммы влезает ВСЯ её ячейка.
    Смысл не в цене, а в reduce: если части одной ячейки разметили две разные
    модели, имена тем сводятся в одну сводку из двух разных словарей.
    Замер 07-31 на корпусе (experiments/_band_predicate_probe_2026-07-31.py):

        предикат               flash частей   срок    смешанных ячеек
        по части (наивный)             2206   4.41с                39
        по ячейке (вариант 3)          2246   4.49с                 0

    +0.08 суток за ноль смешанных ячеек. Решение принято до этого модуля.

ПОЧЕМУ EXISTS, А НЕ ОКОННЫЙ bool_or
    Предикат полосы просится записать как
        bool_or(...) OVER (PARTITION BY author_month_id)
    но такой SELECT нельзя взять под FOR UPDATE: Postgres отвечает «FOR UPDATE
    is not allowed with window functions». Застолбление части обязано быть
    атомарным, значит FOR UPDATE неотменяем, а оконная функция — отменяема.
    EXISTS по той же таблице даёт тот же ответ строка-в-строку (проверено
    замером, см. probe) и с FOR UPDATE уживается.
"""
from sqlalchemy import update, select, null, and_, exists
from datetime import datetime, timezone, timedelta

import constants
from database.models.AuthorPart import AuthorPart
from helpers.logger import internal_logger as logger


# --------------------------------------------------------------------------
# предикаты
# --------------------------------------------------------------------------

def _cell_over_gemma(outer):
    """EXISTS-предикат «в ячейке этой части есть часть, не влезающая в Гемму».

    outer — алиас author_part, для которого считаем полосу. Коррелированный
    подзапрос идёт по той же таблице, поэтому нужен второй алиас.
    """
    sibling = AuthorPart.__table__.alias("sib")
    return exists(
        select(1).select_from(sibling).where(and_(
            sibling.c.author_month_id == outer.author_month_id,
            (sibling.c.tokens_output > constants.GEMMA_TOKENS_OUTPUT)
            | (sibling.c.tokens_input > constants.GEMMA_TOKENS_INPUT),
        ))
    )


# Свободная часть: не застолблена, не размечена и не исчерпала попытки.
# status IS NOT TRUE, а не != True: NULL в сравнении дал бы NULL, и свежая
# часть выпала бы из отбора.
_FREE = (
    AuthorPart.model.is_(None),
    AuthorPart.status.is_not(True),
    AuthorPart.retries < constants.MAX_PART_RETRIES,
)

_COLS = (
    AuthorPart.id,
    AuthorPart.author_month_id,
    AuthorPart.part_no,
    AuthorPart.part_total,
    AuthorPart.post_count,
    AuthorPart.tokens_input,
    AuthorPart.tokens_output,
)


# --------------------------------------------------------------------------
# GETTERS — отбор и застолбление
# --------------------------------------------------------------------------

def get_initial_giant_part(session):
    """Сид полосы flash-lite: самая тяжёлая свободная часть в её бюджете.

    Бюджет — строгое «меньше», как у get_initial_giant: часть ровно в потолок
    модели не оставляет места промпту.
    """
    logger.debug("Called function")
    stmt = (select(*_COLS)
            .where(*_FREE,
                   AuthorPart.tokens_input < constants.GEMINI_TOKENS_INPUT,
                   AuthorPart.tokens_output < constants.GEMINI_TOKENS_OUTPUT)
            .order_by(AuthorPart.tokens_input.desc())
            .limit(1)
            .with_for_update(skip_locked=True))
    return session.execute(stmt).first()


def get_small_for_gemini_part(session):
    """Сид flash-lite без ограничения сверху — забирает всё, что осталось.

    Нужна как хвост прохода: после того как Гемма разобрала свою полосу,
    остаток обязан достаться flash-lite, иначе части зависнут навсегда.
    """
    logger.debug("Called function")
    stmt = (select(*_COLS)
            .where(*_FREE)
            .order_by(AuthorPart.tokens_input.desc())
            .limit(1)
            .with_for_update(skip_locked=True))
    return session.execute(stmt).first()


def get_small_for_gemma_part(session):
    """Сид полосы Геммы: самая лёгкая свободная часть, ЧЬЯ ЯЧЕЙКА ЦЕЛИКОМ влезает.

    Предикат по ячейке (вариант 3) — см. докстринг модуля. Проверка бюджета
    самой части тут не нужна и была бы вредной: если ячейка влезает целиком,
    то влезает и каждая её часть, а лишнее условие маскировало бы расхождение.
    """
    logger.debug("Called function")
    stmt = (select(*_COLS)
            .where(*_FREE, ~_cell_over_gemma(AuthorPart))
            .order_by(AuthorPart.tokens_input.asc())
            .limit(1)
            .with_for_update(skip_locked=True))
    return session.execute(stmt).first()


def get_remains_part_for_gemini(session, tokens_input, tokens_output):
    """Добор в тот же запрос: часть, влезающая в ОСТАТОК бюджета.

    Зовётся только пока набрано меньше GEMINI_CELLS_PER_REQUEST частей.
    При K=1 не зовётся ни разу.
    """
    logger.debug("Called function")
    stmt = (select(*_COLS)
            .where(*_FREE,
                   AuthorPart.tokens_input <= tokens_input,
                   AuthorPart.tokens_output <= tokens_output)
            .order_by((AuthorPart.tokens_input / AuthorPart.tokens_output).desc())
            .limit(1)
            .with_for_update(skip_locked=True))
    return session.execute(stmt).first()


def get_remains_part_for_gemma(session, tokens_input, tokens_output):
    """Добор для Геммы. Полоса по ячейке держится и здесь.

    Без этого условия добор затащил бы в запрос Геммы часть из ячейки,
    которая целиком в Гемму не влезает, — ровно та смешанная ячейка, ради
    отсутствия которой предикат и выбран.
    """
    logger.debug("Called function")
    stmt = (select(*_COLS)
            .where(*_FREE,
                   ~_cell_over_gemma(AuthorPart),
                   AuthorPart.tokens_input <= tokens_input,
                   AuthorPart.tokens_output <= tokens_output)
            .order_by((AuthorPart.tokens_input / AuthorPart.tokens_output).asc())
            .limit(1)
            .with_for_update(skip_locked=True))
    return session.execute(stmt).first()


def get_bugged_parts(session, timer):
    """Сироты: часть застолблена (model проставлен), но статус так и не пришёл.

    Тот же предикат, что get_bugged_cells: status IS NULL AND model IS NOT NULL
    AND created_at < cutoff. created_at ставит update_part в момент запроса,
    поэтому «висит дольше timer минут» считается именно от запроса.

    with_for_update(skip_locked=True) — НЕ копия из селекторов, а заплатка по
    замеру. У get_bugged_cells (author_month) блокировки нет вовсе, и на гонке
    двух сметателей это видно сразу: замер 08-01 на 800 состаренных частях дал
    «SWEEPER-1: вернул 800» и «SWEEPER-2: вернул 800» — оба выбрали один и тот
    же список и оба его отпустили.

    Само по себе это не портит данные: release_part идемпотентна, и база после
    двойного свипа была чистой. Опасна не пара сметателей, а сметатель против
    ЖИВОГО раннера. Без блокировки между SELECT и UPDATE есть окно: часть можно
    успеть отпустить, раннер её тут же застолбит заново, а второй сметатель,
    держащий устаревший список, снимет свежее застолбление — и одна часть уедет
    в модель дважды.

    Блокировка это окно закрывает: строки, взятые первым сметателем, второй
    пропускает, а раннер не может застолбить заблокированную строку (его отбор
    тоже идёт под FOR UPDATE, да и model IS NULL у сироты не выполняется).
    Локи держатся до commit UnitOfWork, то есть до конца release_part.
    """
    cutoff = datetime.now(timezone.utc) - timedelta(minutes=timer)
    rows = session.execute(
        select(AuthorPart.id)
        .where(AuthorPart.status.is_not(True),
               AuthorPart.model.is_not(None),
               AuthorPart.created_at < cutoff)
        .order_by(AuthorPart.id)
        .with_for_update(skip_locked=True)
    ).all()
    return rows


# --------------------------------------------------------------------------
# SETTERS
# --------------------------------------------------------------------------

def update_part(session, part_id, model):
    """Застолбить часть: проставить model и время запроса.

    created_at — не «когда создана строка», а «когда часть ушла в модель».
    По нему сметатель считает, что часть зависла, поэтому ставить его обязан
    тот же UPDATE, что проставляет model, — иначе между ними есть окно, в
    котором часть застолблена и невидима сметателю.

    session.commit() здесь НЕ зовётся, в отличие от db_authormonth.update_cell
    (тот нарушает контракт database/uow.py:3 — коммитит внутри чужой UoW, и
    следствие этого не гонка, а сироты: смерть процесса в середине набора
    оставляет уже застолблённые части). Коммитит владелец UnitOfWork.
    """
    logger.debug("Called function")
    result = session.execute(
        update(AuthorPart)
        .where(AuthorPart.id == part_id)
        .values(model=model, created_at=datetime.now(timezone.utc))
    )
    return result.rowcount


def part_success_status(session, part_id, summary=None, themes=None):
    """Часть вернулась целой (или потеряла меньше порога)."""
    result = session.execute(
        update(AuthorPart)
        .values(status=True, summary=summary, themes=themes)
        .where(AuthorPart.id == part_id))
    return result.rowcount


def part_failed_status(session, part_id):
    """Часть забракована. retries растёт — по нему её найдёт отдельный проход."""
    result = session.execute(
        update(AuthorPart)
        .values(status=False, model=None, created_at=None,
                retries=AuthorPart.retries + 1)
        .where(AuthorPart.id == part_id))
    return result.rowcount


def release_part(session, part_id):
    """Вернуть часть в пул: снять застолбление и всё, что успел записать лист.

    themes=null(), а НЕ None. Колонка JSONB, и у SQLAlchemy JSON-типы по
    умолчанию (none_as_null=False) переводят питоновский None в JSON-значение
    'null', а не в SQL NULL. Это не теория: в author_month лежат ТРИ строки,
    прошедшие через release_cell до того, как там появился null(), — у них
    themes = 'null'::jsonb, и предикат `themes IS NULL` для них ложен.
    Любой будущий фильтр «тем нет» такую строку молча не увидит.

    retries сознательно НЕ трогается: освобождение — не отмена попытки.
    Сметатель возвращает часть в пул после зависшего запроса, и если бы он
    заодно обнулял счётчик, часть с битым текстом крутилась бы вечно.
    """
    result = session.execute(
        update(AuthorPart)
        .values(model=None, status=None, created_at=None,
                summary=None, themes=null())
        .where(AuthorPart.id == part_id))
    return result.rowcount
