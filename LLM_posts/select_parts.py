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


def _collect(session, model_name, budget_input, budget_output, k, seed_fn, remains_fn):
    """Общее тело трёх селекторов.

    seed_fn(session)                         -> первая часть набора
    remains_fn(session, ost_in, ost_out)     -> добор в остаток бюджета

    Цикл добора ограничен ДВУМЯ условиями, и порядок важен: сначала счётчик
    штук, потом бюджет. Пока len(parts) < k — спрашиваем добор; кончился
    бюджет — remains_fn вернёт None и набор закроется раньше.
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
    while len(parts) < k:
        part = remains_fn(session,
                          budget_input - tokens_input,
                          budget_output - tokens_output)
        if part is None:
            break
        tokens_input, tokens_output = _take(
            session, part, model_name, parts, tokens_input, tokens_output)

    logger.success(f"{model_name}: набрано {len(parts)} частей при K={k}, "
                   f"{tokens_input} in / {tokens_output} out")
    return parts


def gemini_giant_part(model):
    """flash-lite, сид «самая тяжёлая свободная часть в бюджете модели».

    model — [tokens_input, tokens_output, имя_модели], форма как у select_cells.
    """
    budget_input, budget_output, model_name = model
    with UnitOfWork() as uow:
        return _collect(uow.session, model_name, budget_input, budget_output,
                        constants.GEMINI_CELLS_PER_REQUEST,
                        db_authorpart.get_initial_giant_part,
                        db_authorpart.get_remains_part_for_gemini)


def gemini_part(model):
    """flash-lite без верхнего ограничения — СТРАХОВКА, а не рабочая ветка.

    ПРИ СОГЛАСОВАННЫХ КОНСТАНТАХ ЭТА ВЕТКА НЕДОСТИЖИМА, и это доказуемо, а не
    наблюдение. Планировщик проверкой 5 требует, чтобы не осталось ни одной
    части с
        tokens_input >= GEMINI_TOKENS_INPUT OR tokens_output >= GEMINI_TOKENS_OUTPUT
    и при ненулевом счётчике делает ROLLBACK и не даёт стартовать. Предикат сида
    gemini_giant_part — ровно отрицание этого выражения. Значит любая
    существующая часть под сид гиганта подходит, гигант возвращает строку, пока
    в пуле есть хоть что-то, и до хвоста очередь не доходит никогда.

    Замер на ПОЛНОМ корпусе 07-31 (9 518 частей, ROLLBACK):
        проверка 5 (OVER_BUDGET)                    0
        подходят под сид gemini_giant_part      9 518
        не подходят (только их взял бы хвост)       0
        строк, где OVER_BUDGET <> NOT(сид гиганта)  0   -> предикаты тождественны

    ЗАЧЕМ ТОГДА ОСТАВЛЕНА. Тождество держится, пока constants те же, что были в
    момент нарезки. Если GEMINI_TOKENS_* опустить ПОСЛЕ того, как author_part
    записана, часть станет «за бюджетом» задним числом. Дальше возможны ДВА
    исхода, и второй хуже первого:

      1. разъезд ПОЛНЫЙ — за бюджетом оказались все оставшиеся части. Гигант
         вернёт None при непустом пуле, раннер решит, что полоса исчерпана, и
         остановится. Это видно сразу: прогон кончился раньше времени;

      2. разъезд ЧАСТИЧНЫЙ — часть частей за бюджетом, часть нет. Гигант
         продолжит отдавать те, что влезают, раннер НЕ встанет, спокойно
         доработает до конца и оставит остаток неразмеченным. Заметно это
         только по счётчику в самом конце — то есть на пятые сутки, когда
         переспрашивать дорого.

    Хвостовой селектор ловит оба: он берёт часть без верхней границы, и в обоих
    случаях остаток достанется ему, а не зависнет. Расхождение констант между
    машинами в этом проекте случалось трижды (на VPS GEMINI_TOKENS_OUTPUT
    отставал, там стояло 18_000), так что сценарий не гипотетический.

    Поэтому ветка не удалена, но кричит: если она когда-нибудь вернёт часть,
    значит константы разъехались с нарезкой, и это надо чинить, а не переживать.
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
    """Гемма. Сид и добор — только части, чья ЯЧЕЙКА ЦЕЛИКОМ влезает в её бюджет."""
    budget_input, budget_output, model_name = model
    with UnitOfWork() as uow:
        return _collect(uow.session, model_name, budget_input, budget_output,
                        constants.GEMMA_CELLS_PER_REQUEST,
                        db_authorpart.get_small_for_gemma_part,
                        db_authorpart.get_remains_part_for_gemma)
