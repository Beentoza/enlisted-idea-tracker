import asyncio

from google.genai import errors

import constants
from architect.separate_suggestions import select_cut_topic, AI_request
from architect.separate_suggestions.route_cut_topics import route_topic, release_topic, mark_oversized
from architect.separate_suggestions.validate_AI_response import format_answer
from database.db_functions import db_suggestion
from database.uow import UnitOfWork
from helpers.logger import internal_logger as logger


async def sweep_orphans() -> None:
    """If bug happened and topic didn't get a status within
    constants.CUT_DEADLINE_MIN minutes, we're clearing it: removing model and status"""
    logger.info("Cleaner started work")
    while True:

        with UnitOfWork() as uow:
            rows = db_suggestion.get_bugged_topics(uow.session, constants.CUT_DEADLINE_MIN)
            for (topic_id,) in rows:
                db_suggestion.release_topic(uow.session, topic_id)

        await asyncio.sleep(constants.CUT_SWEEPER_POLL_SEC)


async def launch_cut(worker_no: int = 0) -> None:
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
            [constants.CUT_TOKENS_INPUT, constants.CUT_TOKENS_OUTPUT, constants.SLM_MODEL])

        if topic is None:
            logger.info(f"{tag}: no free topics left, band is closed")
            break

        payload = await asyncio.to_thread(select_cut_topic.body_by_topic, topic.topic_id)
        if payload is None:
            await asyncio.to_thread(release_topic, topic.topic_id)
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
            await asyncio.to_thread(release_topic, topic.topic_id)
            await asyncio.sleep(60 * 15)
            continue
        except AI_request.AnswerTooLong:
            await asyncio.to_thread(mark_oversized, topic.topic_id)
            continue
        except errors.ClientError as e:
            logger.error(f"topic {topic.topic_id} rejected by api: {e}")
            await asyncio.to_thread(route_topic, topic.topic_id, None, f"api_{e.code}")
            continue

        ideas, dropped, reason = format_answer(response, f"{payload['title']} {payload['text_clean']}")
        await asyncio.to_thread(route_topic, topic.topic_id, ideas,
                                reason or ("broken_answer" if response else "no_answer"), dropped)


async def router() -> None:
    logger.info("Router started work")
    sweeper = asyncio.create_task(sweep_orphans())
    await asyncio.gather(*[launch_cut(i) for i in range(constants.CUT_WORKERS)])
    sweeper.cancel()
    logger.info("All workers are done, cleaner stopped")


if __name__ == "__main__":
    asyncio.run(router())
