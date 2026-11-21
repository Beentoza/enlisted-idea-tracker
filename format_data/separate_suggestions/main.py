import asyncio

from sqlalchemy import text

from google.genai import errors

import constants
from format_data.separate_suggestions import flash_cut, AI_request, select_cut_topic
from format_data.separate_suggestions.route_cut_topics import route_topic, release_topic
from format_data.separate_suggestions.validate_AI_response import format_answer
from database.db_functions import db_suggestion
from database.factory import create_session_factory
from database.uow import UnitOfWork
from helpers.logger import internal_logger as logger
from helpers.AI_requests import AnswerTooLong


_active_topics: set[int] = set()


async def sweep_orphans(*, session_local) -> None:
    """Release expired claims only when no local worker is still processing them."""
    logger.info("Cleaner started work")
    while True:

        async with UnitOfWork(session_local) as uow:
            rows = await db_suggestion.get_bugged_topics(uow.session, constants.CUT_DEADLINE_MIN)
            for (topic_id,) in rows:
                if topic_id not in _active_topics:
                    await db_suggestion.release_topic(uow.session, topic_id)

        await asyncio.sleep(constants.CUT_SWEEPER_POLL_SEC)


async def launch_cut(worker_no: int = 0, *, session_local, flash=False, upstream_done=None) -> None:
    """Main function of the cut, working for a few workers at once.

    Workers don't speed the run up - it's held by the quota, _tpm_reserve paces
    them. They are here against the tail: most answers come in seconds, but a
    single request can hang for many minutes
    """
    model = constants.LLM_MODEL if flash else constants.SLM_MODEL
    budgets = ([constants.CUT_FLASH_TOKENS_INPUT, constants.CUT_FLASH_TOKENS_OUTPUT, model]
               if flash else [constants.CUT_TOKENS_INPUT, constants.CUT_TOKENS_OUTPUT, model])
    request_cut = flash_cut.cut if flash else AI_request.cut
    tag = f"{model}#{worker_no}"
    logger.info(f"{tag} started work")
    while True:
        topic = await select_cut_topic.cut_topic(
            budgets, session_local=session_local, flash=flash)

        if topic is None:
            if upstream_done is not None and not upstream_done.is_set():
                await asyncio.sleep(5)
                continue
            logger.info(f"{tag}: no free topics left, band is closed")
            break

        _active_topics.add(topic.topic_id)
        try:
            if flash and topic.tokens_input >= constants.CUT_FLASH_TOKENS_INPUT:
                await route_topic(topic.topic_id, None, "input_limit",
                                  claimed_at=topic.claimed_at, session_local=session_local)
                continue
            payload = await select_cut_topic.body_by_topic(topic.topic_id, session_local=session_local)
            if payload is None:
                await release_topic(topic.topic_id, topic.claimed_at, session_local=session_local)
                continue

            payload["forum"] = topic.forum
            request = await asyncio.to_thread(AI_request.serialize, payload)
            try:
                response = await asyncio.to_thread(
                    request_cut, request,
                    topic.tokens_input, forum=topic.forum)
            except SystemExit as e:
                # releasing before the sleep, unlike annotation: sleep is 15 minutes and
                # CUT_DEADLINE_MIN is 15 too, so the sweeper would be freeing the topic
                # right when this worker wakes up on it
                logger.error(f"Daily quota expired (code: {e.code}), sleeping for 15 min")
                await release_topic(topic.topic_id, topic.claimed_at, session_local=session_local)
                await asyncio.sleep(60 * 15)
                continue
            except AnswerTooLong:
                await route_topic(topic.topic_id, None, "max_tokens",
                                  claimed_at=topic.claimed_at, session_local=session_local)
                continue
            except errors.ClientError as e:
                logger.error(f"topic {topic.topic_id} rejected by api: {e}")
                await route_topic(topic.topic_id, None, f"api_{e.code}", claimed_at=topic.claimed_at, session_local=session_local)
                continue

            ideas, dropped, reason = format_answer(response, f"{payload['title']} {payload['text_clean']}", forum=topic.forum)
            await route_topic(topic.topic_id, ideas,
                                    reason or ("broken_answer" if response else "no_answer"), dropped, topic.claimed_at, session_local=session_local, cut_late=flash)
        finally:
            _active_topics.discard(topic.topic_id)


async def router() -> None:
    # Only one router may sweep claims in this database. The session lock is
    # released by PostgreSQL even if the process crashes.
    engine, session_local = create_session_factory(
        constants.ASYNC_POOL_SIZE, constants.ASYNC_MAX_OVERFLOW, constants.ASYNC_POOL_TIMEOUT,
    )
    try:
        async with engine.connect() as connection:
            owns_lock = await connection.scalar(text("SELECT pg_try_advisory_lock(71030, 1)"))
            await connection.commit()
            if not owns_lock:
                raise RuntimeError("Another cut router is already running")
            try:
                logger.info("Router started work")
                sweeper = asyncio.create_task(sweep_orphans(session_local=session_local))
                gemma_done = asyncio.Event()
                workers = [asyncio.create_task(launch_cut(i, session_local=session_local))
                           for i in range(constants.CUT_WORKERS)]
                flash_workers = [asyncio.create_task(launch_cut(
                    i, session_local=session_local, flash=True, upstream_done=gemma_done))
                    for i in range(constants.CUT_FLASH_WORKERS)]
                async def wait_for_gemma():
                    await asyncio.gather(*workers)
                    gemma_done.set()

                gemma_waiter = asyncio.create_task(wait_for_gemma())
                tasks = [sweeper, *workers, *flash_workers, gemma_waiter]
                try:
                    await asyncio.gather(gemma_waiter, *flash_workers)
                finally:
                    for task in tasks:
                        if not task.done():
                            task.cancel()
                    await asyncio.gather(*tasks, return_exceptions=True)
                    await asyncio.get_running_loop().shutdown_default_executor()
                logger.info("All workers are done, cleaner stopped")
            finally:
                await connection.execute(text("SELECT pg_advisory_unlock(71030, 1)"))
                await connection.commit()
    finally:
        await engine.dispose()


if __name__ == "__main__":
    asyncio.run(router())
