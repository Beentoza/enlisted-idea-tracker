import argparse
import asyncio
from concurrent.futures import ThreadPoolExecutor

import constants
from format_data.architect.patchones_suggestions_match import select_suggestion, AI_request
from format_data.architect.patchones_suggestions_match.route_judge import route_judge, release_suggestion
from format_data.architect.patchones_suggestions_match.validate_judge_response import format_answer
from database.db_functions import db_suggestion
from database.factory import create_session_factory
from database.uow import UnitOfWork
from helpers.logger import internal_logger as logger


async def sweep_orphans(*, session_local) -> None:
    """If bug happened and a suggestion didn't get a status within
    constants.JUDGE_DEADLINE_MIN minutes, we're clearing it: removing model and status"""
    logger.info("Cleaner started work")
    while True:

        async with UnitOfWork(session_local) as uow:
            rows = await db_suggestion.get_bugged_judges(uow.session, constants.JUDGE_DEADLINE_MIN)
            for (suggestion_id,) in rows:
                await db_suggestion.release_suggestion_judge(uow.session, suggestion_id)

        await asyncio.sleep(constants.JUDGE_SWEEPER_POLL_SEC)


async def launch_judge(worker_no: int, model: str, *, session_local, lang) -> None:
    """Main function of the judge, working for a few workers at once."""
    tag = f"{model}#{worker_no}"
    logger.info(f"{tag} started work")
    while True:
        suggestion = await select_suggestion.take_suggestion( model, session_local=session_local, lang=lang)
        if suggestion is None:
            logger.info(f"{tag}: no free suggestions left, band is closed")
            break

        created_at = await select_suggestion.topic_context(suggestion.topic_id, session_local=session_local)
        if created_at is None:
            await release_suggestion(suggestion.id, session_local=session_local)
            continue

        candidates = await select_suggestion.pending_candidates(suggestion.id, session_local=session_local, lang=lang)
        if not candidates:
            await route_judge(suggestion.id, None, "no_candidates", session_local=session_local)
            continue

        try:
            items, err = await asyncio.to_thread(
                AI_request.judge, suggestion.suggestion,
                created_at, candidates, model, lang)
        except SystemExit as e:
            logger.error(f"Daily quota expired (code: {e.code}), sleeping for 15 min")
            await release_suggestion(suggestion.id, session_local=session_local)
            await asyncio.sleep(60 * 15)
            continue

        verdicts = format_answer(items, [c["id"] for c in candidates]) if items else None
        reason = err or "invalid_verdicts"
        missing = len(candidates) - len(verdicts or [])
        await route_judge(suggestion.id, verdicts, reason, missing, session_local=session_local)


async def router(lang) -> None:
    engine, session_local = create_session_factory(
        constants.ASYNC_POOL_SIZE, constants.ASYNC_MAX_OVERFLOW, constants.ASYNC_POOL_TIMEOUT,
    )
    try:
        logger.info("Router started work")
        workers = constants.OR_JUDGE_WORKERS + constants.NIM_JUDGE_WORKERS
        asyncio.get_running_loop().set_default_executor(ThreadPoolExecutor(max_workers=workers + 4))
        cleaner = asyncio.create_task(sweep_orphans(session_local=session_local))
        worker_tasks = [
            *[asyncio.create_task(launch_judge(i, constants.OR_MODEL, session_local=session_local, lang=lang))
              for i in range(constants.OR_JUDGE_WORKERS)],
            *[asyncio.create_task(launch_judge(i, constants.NIM_MODEL, session_local=session_local, lang=lang))
              for i in range(constants.NIM_JUDGE_WORKERS)],
        ]
        try:
            await asyncio.gather(*worker_tasks)
        finally:
            for task in [cleaner, *worker_tasks]:
                if not task.done():
                    task.cancel()
            await asyncio.gather(cleaner, *worker_tasks, return_exceptions=True)
            await asyncio.get_running_loop().shutdown_default_executor()
    finally:
        await engine.dispose()


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--lang", choices=("ru", "en"), default="ru")
    args = parser.parse_args()
    asyncio.run(router(lang=args.lang))
