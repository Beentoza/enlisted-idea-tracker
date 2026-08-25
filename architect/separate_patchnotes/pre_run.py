from sqlalchemy import text

import constants
from database.uow import UnitOfWork
from helpers.logger import internal_logger as logger

patch_cats = ", ".join(str(c) for c in constants.PATCH_CATS)

chars_per_token = constants.CHARS_PER_TOKEN          # how many symbols for 1 token
output_base = constants.PATCH_OUTPUT_BASE            # fixed part of the answer
output_per_char = constants.PATCH_OUTPUT_PER_CHAR    # output tokens per 1 symbol of body


sql_load_patch_updates = f"""
INSERT INTO updates (news_id, title, text, published_at)
SELECT t.topic_id, t.title, p.text_clean, t.created_at::date
FROM topics t
CROSS JOIN LATERAL (
    SELECT p.text_clean
    FROM posts p
    WHERE p.topic_id = t.topic_id AND p.post_number = 1
    ORDER BY p.forum_post_id
    LIMIT 1
) p
WHERE t.category_id IN ({patch_cats})
  AND t.title IS NOT NULL
  AND p.text_clean IS NOT NULL
ON CONFLICT (news_id) DO NOTHING
"""

sql_tokens_input = f"""
UPDATE updates
SET tokens_input = round((char_length(title) + char_length(text))
                             / {chars_per_token})::int
"""

sql_tokens_output = f"""
UPDATE updates
SET tokens_output = round({output_base} + {output_per_char} * char_length(text))::int
"""


steps = [
    ("updates", sql_load_patch_updates),
    ("updates.tokens_input", sql_tokens_input),
    ("updates.tokens_output", sql_tokens_output),
]


def pre_run():
    with UnitOfWork() as uow:
        for name, sql in steps:
            rows = uow.session.execute(text(sql)).rowcount
            logger.info(f"{name}: {rows} rows")
    logger.success("pre_run done")


if __name__ == "__main__":
    pre_run()
