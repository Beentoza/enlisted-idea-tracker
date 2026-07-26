import time
from helpers.logger import internal_logger as logger
from main import get, minimal_timesleep
from database.uow import UnitOfWork
from database.db_functions.db_topic import (
    get_topics_missing_highest_post_number,
    update_topic_highest_post_number,
)

# сколько тем пишем одной транзакцией (одна UoW на чанк, а не на тему)
CHUNK = 50


def backfill_highest_post_number():
    """Догоняет старые темы полем highest_post_number, которое краул раньше
    получал в каждом /t/{slug}/{id}.json, но не сохранял (см. topic.py).
    Идемпотентно: берёт только темы с highest_post_number IS NULL, поэтому
    можно прерывать и перезапускать — уже забэкфилленные не трогает.
    """
    logger.info("Started backfilling topics.highest_post_number")

    with UnitOfWork() as uow:
        rows = get_topics_missing_highest_post_number(uow.session)  # [(topic_id, slug), ...]
    total = len(rows)
    logger.info(f"Topics to backfill: {total}")

    for start in range(0, total, CHUNK):
        chunk = rows[start:start + CHUNK]
        with UnitOfWork() as uow:
            for topic_id, slug in chunk:
                time.sleep(minimal_timesleep)
                try:
                    topic = get(f'/t/{slug}/{topic_id}.json')
                except Exception as e:
                    logger.error(f"topic {topic_id} ({slug}): {e}")
                    continue

                highest = topic.get('highest_post_number')
                update_topic_highest_post_number(uow.session, topic_id, highest)
                logger.info(f"topic {topic_id} ({slug}): highest_post_number={highest}")

        logger.success(f"Committed topics {start}..{start + len(chunk)} / {total}")


if __name__ == "__main__":
    backfill_highest_post_number()
