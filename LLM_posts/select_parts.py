"""Отбор ЧАСТЕЙ под запрос. Замена select_cells для листового прохода.

ЧТО ЗДЕСЬ ИНАЧЕ, ЧЕМ В select_cells
    select_cells набивает запрос ячейками, пока не выберет бюджет модели
    (select_cells.py:25-33 — цикл без счётчика). Константы
    GEMINI_CELLS_PER_REQUEST / GEMMA_CELLS_PER_REQUEST существуют с фазы 4, но
    их не читает ни один селектор: единственный их потребитель — печать оценки
    в plan_parts.report(). То есть в бою в один запрос по-прежнему уезжает
    8-15 ячеек.

    Это ровно тот режим, который _diagnosis_2026-07-28.md §1 и §5 назвал
    причиной залипания разметки. Замер соло против батча на ОДНОМ тексте
    промпта и ОДНИХ ячейках: промахи по neutral 0 из 19 против 4 из 19, число
    тем упало во всех восьми ячейках без исключения. В базе 12 закрытых ячеек
    из 43 размечены целиком в neutral.

    Здесь K — верхняя граница ПО ШТУКАМ и она главнее: цикл добора крутится,
    пока набрано меньше K частей, а бюджет модели остаётся потолком, а не целью
    набивки. При K=1 (flash-lite) тело цикла не выполняется ни разу — одна
    часть, один запрос.

ПОЛОСА — ПО ЯЧЕЙКЕ
    Часть уходит Гемме, только если в бюджет Геммы влезает вся её ячейка.
    Предикат живёт в db_authorpart (EXISTS, а не оконный bool_or: с FOR UPDATE
    оконные функции несовместимы). Обоснование и замер — там же.

ЗАСТОЛБЛЕНИЕ
    Часть застолбляется в тот же момент, когда попадает в набор:
    with_for_update(skip_locked=True) на отборе + update_part сразу за ним.
    Второй процесс такую строку уже не увидит — у неё model IS NOT NULL.
"""
import constants
from database.uow import UnitOfWork
from database.db_functions import db_authorpart
from helpers.logger import internal_logger as logger


def _take(session, part, model, parts, tokens_input, tokens_output):
    """Застолбить часть и добавить её в набор. Возвращает обновлённые счётчики."""
    db_authorpart.update_part(session, part.id, model)
    parts.append(part)
    return tokens_input + part.tokens_input, tokens_output + part.tokens_output


def _collect(session, model_name, budget_input, budget_output, cell_count, seed_fn, remains_fn):
    """Function to get cells
    # session - uow.session
    # model_name - gemini|gemma
    # budget_input - model token_input
    # budget_output - model token_output
    # cell_count - count of cells which should be taken by 1
    # how it should take a first cell
    # remains_fn - if cell_count more than 1, then from
    # TODO переписать логику, чтобы бралась не функция, а как-то по другому
    """
    parts = []
    tokens_input, tokens_output = 0, 0

    seed = seed_fn(session)
    if seed is None:
        return parts

    tokens_input, tokens_output = _take(
        session, seed, model_name, parts, tokens_input, tokens_output)

    # ВЕРХНЯЯ ГРАНИЦА ПО ШТУКАМ. При k=1 в тело не заходим — это и есть «одна
    # часть = один запрос», а не побочный эффект того, что бюджет кончился.
    while len(parts) < cell_count:
        part = remains_fn(session,
                          budget_input - tokens_input,
                          budget_output - tokens_output)
        if part is None:
            break
        tokens_input, tokens_output = _take(
            session, part, model_name, parts, tokens_input, tokens_output)

    logger.success(f"{model_name}: набрано {len(parts)} частей при K={cell_count}, "
                   f"{tokens_input} in / {tokens_output} out")
    return parts


def gemini_giant_part(model):
    """
    Gemini has more input and output limits and better overall, so it takes more massive cells
    """
    budget_input, budget_output, model_name = model
    with UnitOfWork() as uow:
        return _collect(uow.session, model_name, budget_input, budget_output,
                        constants.GEMINI_CELLS_PER_REQUEST,
                        db_authorpart.get_initial_giant_part,
                        db_authorpart.get_remains_part_for_gemini)


def gemini_part(model):
    """
    Right now this function is unused, because cells of gemini = 1
    But if cells need to be changed to 2, it would work
    """
    budget_input, budget_output, model_name = model
    with UnitOfWork() as uow:
        parts = _collect(uow.session, model_name, budget_input, budget_output,
                         constants.GEMINI_CELLS_PER_REQUEST,
                         db_authorpart.get_small_for_gemini_part,
                         db_authorpart.get_remains_part_for_gemini)
    if parts:
        logger.error(
            f"ХВОСТОВОЙ СЕЛЕКТОР СРАБОТАЛ ({len(parts)} частей: "
            f"{[p.id for p in parts]}). При согласованных константах это "
            f"невозможно: значит constants.GEMINI_TOKENS_* разошлись с теми, по "
            f"которым резалась author_part, и часть выпала из бюджета задним "
            f"числом. Сверить constants.py с машиной, где делалась нарезка.")
    return parts


def gemma_part(model):
    """Gemma part of work"""
    budget_input, budget_output, model_name = model
    with UnitOfWork() as uow:
        return _collect(uow.session, model_name, budget_input, budget_output,
                        constants.GEMMA_CELLS_PER_REQUEST,
                        db_authorpart.get_small_for_gemma_part,
                        db_authorpart.get_remains_part_for_gemma)
