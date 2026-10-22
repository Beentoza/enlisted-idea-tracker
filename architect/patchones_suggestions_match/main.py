import asyncio
from concurrent.futures import ThreadPoolExecutor

import constants
from architect.patchones_suggestions_match import select_suggestion, AI_request
from architect.patchones_suggestions_match.route_judge import route_judge, release_suggestion
from architect.patchones_suggestions_match.validate_judge_response import format_answer
from database.db_functions import db_suggestion
from database.uow import UnitOfWork
from helpers.logger import internal_logger as logger


async def sweep_orphans() -> None:
    """If bug happened and a suggestion didn't get a status within
    constants.JUDGE_DEADLINE_MIN minutes, we're clearing it: removing model and status"""
    logger.info("Cleaner started work")
    while True:

        with UnitOfWork() as uow:
            rows = db_suggestion.get_bugged_judges(uow.session, constants.JUDGE_DEADLINE_MIN)
            for (suggestion_id,) in rows:
                db_suggestion.release_suggestion_judge(uow.session, suggestion_id)

        await asyncio.sleep(constants.JUDGE_SWEEPER_POLL_SEC)


async def launch_judge(worker_no: int = 0, model: str = constants.SLM_MODEL) -> None:
    """Main function of the judge, working for a few workers at once."""
    tag = f"{model}#{worker_no}"
    logger.info(f"{tag} started work")
    while True:
        suggestion = await asyncio.to_thread(select_suggestion.take_suggestion, model)
        if suggestion is None:
            logger.info(f"{tag}: no free suggestions left, band is closed")
            break

        topic = await asyncio.to_thread(select_suggestion.topic_context, suggestion.topic_id)
        if topic is None:
            await asyncio.to_thread(release_suggestion, suggestion.id)
            continue

        candidates = await asyncio.to_thread(select_suggestion.candidates_by_ids,
                                             suggestion.judge_candidate_ids)
        if not candidates:
            await asyncio.to_thread(route_judge, suggestion.id, None, "no_candidates")
            continue

        try:
            items, err = await asyncio.to_thread(
                AI_request.judge, suggestion.suggestion,
                topic["topic_title"], topic["created_at"], candidates, model)
        except SystemExit as e:
            logger.error(f"Daily quote expired (code: {e.code}), sleeping for 15 min")
            await asyncio.to_thread(release_suggestion, suggestion.id)
            await asyncio.sleep(60 * 15)
            continue

        verdicts = format_answer(items, [c["id"] for c in candidates]) if items else None
        reason = err or "invalid_verdicts"
        await asyncio.to_thread(route_judge, suggestion.id, verdicts, reason)


async def router() -> None:
    logger.info("Router started work")
    workers = constants.JUDGE_WORKERS + constants.OR_JUDGE_WORKERS + constants.NIM_JUDGE_WORKERS
    asyncio.get_running_loop().set_default_executor(ThreadPoolExecutor(max_workers=workers + 4))
    await asyncio.gather(
        sweep_orphans(),
        *[launch_judge(i) for i in range(constants.JUDGE_WORKERS)],
        *[launch_judge(i, constants.OR_MODEL) for i in range(constants.OR_JUDGE_WORKERS)],
        *[launch_judge(i, constants.NIM_MODEL) for i in range(constants.NIM_JUDGE_WORKERS)],
    )


if __name__ == "__main__":
    asyncio.run(router())
