import asyncio
import constants
from database.factory import create_session_factory
from database.uow import UnitOfWork
from database.db_functions import db_suggestion
from helpers.logger import internal_logger as logger
from get_data.forum.post_parse import marked_cooked


CHARS_PER_TOKEN_BY_FORUM = {"ru": constants.CHARS_PER_TOKEN_RU, "en": constants.CHARS_PER_TOKEN_EN}


def _budget(topic_id, forum, title, cooked, text_clean):
    text, images = marked_cooked(cooked, forum=forum)
    tokens_input = round((len(title) + len(text or "")) / CHARS_PER_TOKEN_BY_FORUM[forum]) \
        + constants.CUT_TOKENS_PER_IMAGE * len(images)
    tokens_output = round(constants.CUT_OUTPUT_BASE + constants.CUT_OUTPUT_PER_CHAR * len(text_clean or ""))
    return {"topic_id": topic_id, "cut_tokens_input": tokens_input, "cut_tokens_output": tokens_output}


async def pre_run():
    engine, session_local = create_session_factory(
        constants.SYNC_POOL_SIZE, constants.SYNC_MAX_OVERFLOW, constants.SYNC_POOL_TIMEOUT,
    )
    try:
        async with UnitOfWork(session_local) as uow:
            topics = await db_suggestion.get_topics_without_budget(uow.session)
        rows = [_budget(*row) for row in topics]
        for start in range(0, len(rows), 500):
            async with UnitOfWork(session_local) as uow:
                await db_suggestion.set_cut_budgets(uow.session, rows[start:start + 500])
        logger.info(f"topics.cut_tokens: {len(rows)} rows")
        logger.success("pre_run done")
    finally:
        await engine.dispose()


if __name__ == "__main__":
    asyncio.run(pre_run())
