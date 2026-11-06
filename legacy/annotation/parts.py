import constants
from legacy.annotation import select_parts, AI_request, collect_posts
from legacy.annotation.request_parts import request_llm, validate_llm_response
from legacy.annotation.route_parts import mark_failed_parts, route_parts
from database.db_functions import db_authorpart
from database.uow import UnitOfWork
from helpers.logger import internal_logger as logger
import asyncio



async def sweep_orphans() -> None:
    """If bug happened and cell didn't get a status within constants.SWEEPER_TIMER_MIN minutes,
    we're clearing it: removing model and status"""
    logger.info("Cleaner started work")
    while True:

        with UnitOfWork() as uow:
            rows = db_authorpart.get_bugged_parts(uow.session, constants.SWEEPER_TIMER_MIN)
            for (part_id,) in rows:
                db_authorpart.release_part(uow.session, part_id)

        await asyncio.sleep(60 * constants.SWEEPER_TIMER_MIN)


async def launch_llm() -> None:
    """Main function of LLM"""
    logger.info(f"{constants.LLM_MODEL} started work")
    while True:
        parts = await asyncio.to_thread(
            select_parts.llm_giant_part,
            [constants.LLM_TOKENS_INPUT, constants.LLM_TOKENS_OUTPUT, constants.LLM_MODEL])

        if not parts:
            break

        payload = await asyncio.to_thread(collect_posts.batch_posts_by_parts, parts)
        if not payload:
            logger.warning("got cells, but didn't found posts")
            continue
        try:
            response = await asyncio.to_thread(request_llm, payload, constants.LLM_MODEL)
        except SystemExit as e:
            logger.error(f"Daily quota expired (code: {e.code}), "
                         f"sleeping for 15 min")
            await asyncio.sleep(60 * 15)
            continue

        validate_response = validate_llm_response(response, constants.LLM_MODEL)
        if not validate_response:
            await asyncio.to_thread(mark_failed_parts, payload)
            continue

        ok, bad, partial = AI_request.partition_cells(payload, validate_response)
        logger.info(f"posts ok={len(ok)} partial={len(partial)} bad={len(bad)}")
        await asyncio.to_thread(route_parts, ok, partial, bad)
        await asyncio.sleep(100)


async def launch_slm(worker_no: int = 0) -> None:
    """Main function of SLM, working for a few workers at once"""
    tag = f"{constants.SLM_MODEL}#{worker_no}"
    logger.info(f"{tag} started work")
    while True:
        parts = await asyncio.to_thread(
            select_parts.slm_part,
            [constants.SLM_TOKENS_INPUT, constants.SLM_TOKENS_OUTPUT, constants.SLM_MODEL])

        if not parts:
            logger.info(f"{tag}: no free parts left, band is closed")
            break

        payload = await asyncio.to_thread(collect_posts.batch_posts_by_parts, parts)
        if not payload:
            logger.warning(f"{tag} got cells, but didn't found posts")
            continue
        sent = sum(p.tokens_input for p in parts) # count total tokens_input for 1 request

        try:
            response = await asyncio.to_thread(request_llm, payload, constants.SLM_MODEL, sent)
        except SystemExit as e:
            logger.error(f"Daily quota expired (code: {e.code}), "
                         f"sleeping for 15 min")
            await asyncio.sleep(60 * 15)
            continue

        validate_response = validate_llm_response(response, constants.SLM_MODEL)
        if not validate_response:
            await asyncio.to_thread(mark_failed_parts, payload)
            continue

        ok, bad, partial = AI_request.partition_cells(payload, validate_response)
        logger.info(f"{tag} posts ok={len(ok)} partial={len(partial)} bad={len(bad)}")
        await asyncio.to_thread(route_parts, ok, partial, bad)




