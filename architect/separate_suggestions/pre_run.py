from sqlalchemy import text

import constants
from database.uow import UnitOfWork
from helpers.logger import internal_logger as logger

# categories of suggestions section. Tuple repr breaks SQL on one element: "(12,)"
sug_cats = ", ".join(str(c) for c in constants.SUG_CATS)


# moving topics of these categories: title + body of the first post (= the request)
# - LATERAL with LIMIT 1: (topic_id, post_number) is not unique, order makes it repeatable
# - no min length on body: request can be in title only (14% of topics)
# - DO NOTHING: old rows already keep run state (model / status / retries)
sql_load_cut_topics = f"""
INSERT INTO cut_topics (topic_id, title, text_clean)
SELECT t.topic_id, t.title, p.text_clean
FROM topics t
CROSS JOIN LATERAL (
    SELECT p.text_clean
    FROM posts p
    WHERE p.topic_id = t.topic_id AND p.post_number = 1
    ORDER BY p.forum_post_id
    LIMIT 1
) p
WHERE t.category_id IN ({sug_cats})
  AND t.title IS NOT NULL
  AND p.text_clean IS NOT NULL
ON CONFLICT (topic_id) DO NOTHING
"""




steps = [
    ("cut_topics", sql_load_cut_topics)
]


def pre_run():
    with UnitOfWork() as uow:
        for name, sql in steps:
            rows = uow.session.execute(text(sql)).rowcount
            logger.info(f"{name}: {rows} rows")
    logger.success("pre_run done")


if __name__ == "__main__":
    pre_run()
