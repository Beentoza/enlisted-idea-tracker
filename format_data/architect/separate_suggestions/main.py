import asyncio

from sqlalchemy import text

from google.genai import errors

import constants
from format_data.architect.separate_suggestions import select_cut_topic, AI_request
from format_data.architect.separate_suggestions.route_cut_topics import route_topic, release_topic, mark_oversized
from format_data.architect.separate_suggestions.validate_AI_response import format_answer
from database.db_functions import db_suggestion
from database.factory import create_session_factory
from database.uow import UnitOfWork
from helpers.logger import internal_logger as logger


_active_topics: set[int] = set()


async def sweep_orphans(*, session_local) -> None:
    """Release expired claims only when no local worker is still processing them."""
    logger.info("Cleaner started work")
    while True:

        with UnitOfWork(session_local) as uow:
            rows = db_suggestion.get_bugged_topics(uow.session, constants.CUT_DEADLINE_MIN)
            for (topic_id,) in rows:
                if topic_id not in _active_topics:
                    db_suggestion.release_topic(uow.session, topic_id)

        await asyncio.sleep(constants.CUT_SWEEPER_POLL_SEC)


async def launch_cut(worker_no: int = 0, *, session_local) -> None:
    """Main function of the cut, working for a few workers at once.

    Workers don't speed the run up - it's held by the quota, _tpm_reserve paces
    them. They are here against the tail: most answers come in seconds, but a
    single request can hang for many minutes
    """
    tag = f"{constants.SLM_MODEL}#{worker_no}"
    logger.info(f"{tag} started work")
    while True:
        topic = await asyncio.to_thread(
            select_cut_topic.cut_topic,
            [constants.CUT_TOKENS_INPUT, constants.CUT_TOKENS_OUTPUT, constants.SLM_MODEL], session_local=session_local)

        if topic is None:
            logger.info(f"{tag}: no free topics left, band is closed")
            break

        _active_topics.add(topic.topic_id)
        try:
            payload = await asyncio.to_thread(select_cut_topic.body_by_topic, topic.topic_id, session_local=session_local)
            if payload is None:
                await asyncio.to_thread(release_topic, topic.topic_id, topic.claimed_at, session_local=session_local)
                continue

            request = await asyncio.to_thread(AI_request.serialize, payload)
            try:
                response = await asyncio.to_thread(
                    AI_request.cut, request,
                    topic.tokens_input)
            except SystemExit as e:
                # releasing before the sleep, unlike annotation: sleep is 15 minutes and
                # CUT_DEADLINE_MIN is 15 too, so the sweeper would be freeing the topic
                # right when this worker wakes up on it
                logger.error(f"Daily quota expired (code: {e.code}), sleeping for 15 min")
                await asyncio.to_thread(release_topic, topic.topic_id, topic.claimed_at, session_local=session_local)
                await asyncio.sleep(60 * 15)
                continue
            except AI_request.AnswerTooLong:
                await asyncio.to_thread(mark_oversized, topic.topic_id, topic.claimed_at, session_local=session_local)
                continue
            except errors.ClientError as e:
                logger.error(f"topic {topic.topic_id} rejected by api: {e}")
                await asyncio.to_thread(route_topic, topic.topic_id, None, f"api_{e.code}", claimed_at=topic.claimed_at, session_local=session_local)
                continue

            ideas, dropped, reason = format_answer(response, f"{payload['title']} {payload['text_clean']}")
            await asyncio.to_thread(route_topic, topic.topic_id, ideas,
                                    reason or ("broken_answer" if response else "no_answer"), dropped, topic.claimed_at, session_local=session_local)
        finally:
            _active_topics.discard(topic.topic_id)


async def router() -> None:
    # Only one router may sweep claims in this database. The session lock is
    # released by PostgreSQL even if the process crashes.
    engine, session_local = create_session_factory(
        constants.ASYNC_POOL_SIZE, constants.ASYNC_MAX_OVERFLOW, constants.ASYNC_POOL_TIMEOUT,
    )
    try:
        with engine.connect() as connection:
            owns_lock = connection.scalar(text("SELECT pg_try_advisory_lock(71030, 1)"))
            connection.commit()
            if not owns_lock:
                raise RuntimeError("Another cut router is already running")
            try:
                logger.info("Router started work")
                sweeper = asyncio.create_task(sweep_orphans(session_local=session_local))
                workers = [asyncio.create_task(launch_cut(i, session_local=session_local))
                           for i in range(constants.CUT_WORKERS)]
                tasks = [sweeper, *workers]
                try:
                    await asyncio.gather(*workers)
                finally:
                    for task in tasks:
                        if not task.done():
                            task.cancel()
                    await asyncio.gather(*tasks, return_exceptions=True)
                    await asyncio.get_running_loop().shutdown_default_executor()
                logger.info("All workers are done, cleaner stopped")
            finally:
                connection.execute(text("SELECT pg_advisory_unlock(71030, 1)"))
                connection.commit()
    finally:
        engine.dispose()


if __name__ == "__main__":
    asyncio.run(router())
