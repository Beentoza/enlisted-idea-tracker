"""OpenRouter-Gemma раннер в режиме ОДНОГО прогона (one-shot), по образцу main_gemma.py.

Та же Gemma (google/gemma-4-31b-it:free), но через OpenRouter — ОТДЕЛЬНАЯ квота
(аддитивная бесплатная полоса, не трогает GOOGLE_API_KEY). Пул забит (~33% проходит),
ретрай на 429 зашит в LLM_requests.compress_openrouter.

Тянет из ТОГО ЖЕ пула мелких ячеек, что и Gemma (select_cells.gemma_cell), но своим
тегом 'openrouter_gemma' — атомарный skip_locked не даст двум раннерам взять одну ячейку.
Больше воркеров на пуле -> пул мелких ячеек дренится быстрее (обе полосы = Gemma-качество).

Оркестратор (main_dual.py) поднимает новый такой процесс каждые 60 секунд.

Коды возврата:
    0 — батч обработан (в пуле могут быть ещё ячейки);
    3 — свободных ячеек не осталось (пул исчерпан).
"""
from LLM_posts import select_cells, collect_posts, LLM_requests
import constants
from helpers.logger import internal_logger as logger
from database.db_functions import db_authormonth, db_post_tag
from database.uow import UnitOfWork
import sys
import time

or_model = constants.OPENROUTER_NEMOTRON_MODEL

NO_CELLS = 3  # код возврата: свободных ячеек не осталось


def _release(claimed_ids):
    """Вернуть застолблённые ячейки в основной пул (model=NULL), без штрафа retries.
    Уже финализированные (status set) не пострадают — селекторы их не берут по status."""
    with UnitOfWork() as uow:
        for cid in claimed_ids:
            db_authormonth.release_cell(uow.session, cid)


def run_once() -> int:
    t0 = time.time()
    data = select_cells.gemma_cell(
        [constants.OPENROUTER_NEMOTRON_TOKENS_INPUT, constants.OPENROUTER_NEMOTRON_TOKENS_OUTPUT, 'openrouter_gemma']
    )
    logger.info("Got cells")
    if data is None:
        logger.info("No free cells left")
        return NO_CELLS

    claimed_ids = [r.id for r in data]   # для возврата в пул при любом сбое
    try:
        est_in = sum(r.tokens_input for r in data)
        est_out = sum(r.tokens_output for r in data)
        logger.info(f"[MEASURE] authors={len(data)} est_in={est_in} est_out={est_out}")

        cells = collect_posts.batch_posts_by_author_months(data)
        n_posts = sum(len(c["posts"]) for c in cells)
        logger.info("Got posts")
        # compress_openrouter fail-fast: если пул забит/оборвался — бросит RuntimeError,
        # ловим ниже и возвращаем ячейки в пул (их без штрафа заберёт прямая Gemma).
        response = LLM_requests.compress_openrouter(LLM_requests.serialize(cells), llm_model=or_model)
        logger.info("Got response from AI")

        validate_response = LLM_requests.format_answer(response)
        if not validate_response:
            # 200 получен, но JSON не разобрался -> это НЕ занятость пула, а плохой ответ:
            # штрафуем retries, как у Gemma
            logger.warning(f"{or_model} couldn't validate json cells")
            with UnitOfWork() as uow:
                for i in range(len(cells)):
                    db_authormonth.cell_failed_status(uow.session, cells[i]["cell_id"])
            return 0
        logger.info("Response validated")

        ok, bad = LLM_requests.partition_cells(cells, validate_response)
        dt = time.time() - t0
        logger.info(f"[MEASURE] authors={len(data)} posts={n_posts} est_in={est_in} est_out={est_out} ok={len(ok)} bad={len(bad)} dt={dt:.1f}s")

        with UnitOfWork() as uow:
            for got in ok:                                # целые ячейки -> теги в БД
                db_authormonth.cell_success_status(uow.session, got["cell_id"], got.get("summary"), got.get("themes"))
                for post in got["posts"]:
                    db_post_tag.update_post_tag(uow.session, post["post_id"], post["tone"])
            for cell in bad:                              # недобор -> failed; соло-прогон заберёт отдельно
                db_authormonth.cell_failed_status(uow.session, cell["cell_id"])
        return 0

    except Exception as error:
        # пул забит/сеть оборвалась/что угодно -> НЕ крашимся сиротами, возвращаем в пул
        logger.warning(f"{or_model} прогон не удался ({type(error).__name__}: {error}); "
                       f"возвращаю {len(claimed_ids)} ячеек в пул")
        _release(claimed_ids)
        return 0


sys.exit(run_once())
