from sqlalchemy import text

import constants
from database.uow import UnitOfWork
from helpers.logger import internal_logger as logger

# categories of suggestions section. Tuple repr breaks SQL on one element: "(12,)"
sug_cats = ", ".join(str(c) for c in constants.SUG_CATS)

chars_per_token = constants.CHARS_PER_TOKEN      # how many symbols for 1 token
output_base = constants.CUT_OUTPUT_BASE          # fixed part of the answer
output_per_char = constants.CUT_OUTPUT_PER_CHAR  # output tokens per 1 symbol of body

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

# input: all symbols of the request = title + body. Prompt tax is paid on select, not here
sql_tokens_input = f"""
UPDATE cut_topics
SET tokens_input = round((char_length(title) + char_length(text_clean))
                             / {chars_per_token})::int
WHERE tokens_input IS NULL
"""

# output: from body only, ideas are cut from it. Was tested without title
sql_tokens_output = f"""
UPDATE cut_topics
SET tokens_output = round({output_base} + {output_per_char} * char_length(text_clean))::int
WHERE tokens_output IS NULL
"""


steps = [
    ("cut_topics", sql_load_cut_topics),
    ("cut_topics.tokens_input", sql_tokens_input),
    ("cut_topics.tokens_output", sql_tokens_output),
]


def pre_run():
    with UnitOfWork() as uow:
        for name, sql in steps:
            rows = uow.session.execute(text(sql)).rowcount
            logger.info(f"{name}: {rows} rows")
    logger.success("pre_run done")


if __name__ == "__main__":
    pre_run()
