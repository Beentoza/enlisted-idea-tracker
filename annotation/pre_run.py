from sqlalchemy import text

import constants
from database.uow import UnitOfWork
from helpers.logger import internal_logger as logger

# requirements for users to be in wrapper
topics_count = 50
posts_count = 300

min_text_length = 2

part_size = 300
extra_parts = 5 # how many extra parts we try, if cut by part_size doesn't fit token limit

tokens_input_limit = constants.LLM_TOKENS_INPUT
tokens_output_limit = constants.LLM_TOKENS_OUTPUT

chars_per_token = 3.267 # how many symbols for 1 token. Was tested on russian symbols
marker_tokens = 10.46 # tokens for 1 post
output_per_post = 28.6 # output tokens per post
output_base = 172 # 172 because of summary, list of themes and e.t.c.

#making a filter for users, which will be in annotation (wrapper)
sql_reset_eligible = """
update users set wrapped_checked_at = now(), wrapped_eligible = false
"""

sql_mark_eligible = f"""
update users set wrapped_eligible = True from
(select author_id
from topics
group by author_id
having count(*) >= {topics_count} union
select author_id
from posts
group by author_id
having count(*) >= {posts_count}) p
where p.author_id = users.id
"""

# getting posts of this users
sql_load_post_tag = f"""insert into post_tag (forum_post_id, author_id, text_clean,created_at)
select  forum_post_id, author_id, text_clean, posts.created_at
from posts
join users on posts.author_id = users.id
where users.wrapped_eligible is true and length(posts.text_clean) > {min_text_length}
on conflict (forum_post_id) do nothing"""


# separate posts by author and month
# if post_count of this month didn't change - skipping
# if post_count changed - adding new count
sql_author_month = """
insert into author_month (author_id, year_month, post_count)

select author_id, date_trunc('month', created_at)::date as year_month, count(*)
from post_tag
group by author_id, year_month
on conflict (author_id, year_month) do update
SET post_count = excluded.post_count
where author_month.post_count IS DISTINCT FROM excluded.post_count
"""


# making author_part: separating by parts
# - limit by posts amount
# - limit by tokens amount
sql_author_part = f"""
WITH nums AS (
    SELECT am.id AS author_month_id, pt.forum_post_id,
           char_length(pt.text_clean) AS n_chars,
           row_number() OVER (PARTITION BY am.id
                              ORDER BY pt.created_at, pt.forum_post_id) AS rn
    FROM post_tag pt
    JOIN author_month am ON am.author_id  = pt.author_id
                        AND am.year_month = date_trunc('month', pt.created_at)::date
    WHERE pt.part_id IS NULL
),
pref AS (
    SELECT author_month_id, rn,
           sum(n_chars) OVER (PARTITION BY author_month_id ORDER BY rn) AS cum_chars
    FROM nums
),
cells AS (SELECT author_month_id, max(rn) AS p FROM pref GROUP BY author_month_id),
cand AS (
    SELECT c.author_month_id, c.p, n
    FROM cells c
    CROSS JOIN LATERAL generate_series(greatest(ceil(c.p::numeric/{part_size})::int, 1),
                                       greatest(ceil(c.p::numeric/{part_size})::int, 1)
                                           + {extra_parts}) AS n
),
cand_tok AS (
    SELECT cd.author_month_id, cd.n,
           least(k * ceil(cd.p::numeric/cd.n)::int, cd.p)                                  AS hi,
           (k-1) * ceil(cd.p::numeric/cd.n)::int                                           AS lo1,
           least(k * ceil(cd.p::numeric/cd.n)::int, cd.p) - (k-1)*ceil(cd.p::numeric/cd.n)::int AS cnt
    FROM cand cd
    CROSS JOIN LATERAL generate_series(1, ceil(cd.p::numeric / ceil(cd.p::numeric/cd.n))::int) AS k
),
cand_eval AS (
    SELECT t.author_month_id, t.n,
           bool_or(round((h.cum_chars - coalesce(l.cum_chars,0))/{chars_per_token}
                             + {marker_tokens}*t.cnt) >= {tokens_input_limit}
                OR round({output_per_post}*t.cnt + {output_base}) >= {tokens_output_limit})
               AS over_budget
    FROM cand_tok t
    JOIN pref h ON h.author_month_id = t.author_month_id AND h.rn = t.hi
    LEFT JOIN pref l ON l.author_month_id = t.author_month_id AND l.rn = t.lo1
    GROUP BY 1, 2
),

last_no AS (
    SELECT ap.author_month_id, max(ap.part_no) as num
    FROM author_part as ap
    GROUP BY ap.author_month_id
),
geom AS (
    SELECT e.author_month_id, ceil(c.p::numeric / min(e.n))::int AS chunk
    FROM cand_eval e
    JOIN cells c ON c.author_month_id = e.author_month_id
    WHERE NOT e.over_budget
    GROUP BY e.author_month_id, c.p
)
INSERT INTO author_part (author_month_id, part_no, post_count,
                         min_post_id, max_post_id, tokens_input, tokens_output)
SELECT n.author_month_id,
       coalesce(l.num, 0) + ceil(n.rn::numeric / g.chunk)::int,
       count(*)::int,
       min(n.forum_post_id),
       max(n.forum_post_id),
       round(sum(n.n_chars)/{chars_per_token} + {marker_tokens}*count(*))::int,
       round({output_per_post}*count(*) + {output_base})::int
FROM nums n
JOIN geom g ON g.author_month_id = n.author_month_id
LEFT JOIN last_no l ON n.author_month_id = l.author_month_id  
GROUP BY n.author_month_id, 2, l.num;
"""

sql_part_id = """
WITH nums AS (
    SELECT pt.id AS post_tag_id, am.id AS author_month_id,
           row_number() OVER (PARTITION BY am.id
                              ORDER BY pt.created_at, pt.forum_post_id) AS rn
    FROM post_tag pt
    JOIN author_month am ON am.author_id  = pt.author_id
                        AND am.year_month = date_trunc('month', pt.created_at)::date
    WHERE pt.part_id IS NULL
),
geom AS (
    SELECT author_month_id,
           max(post_count) AS chunk,
           min(part_no) - 1 AS last_no
    FROM author_part ap
    WHERE NOT EXISTS (SELECT 1 FROM post_tag pt2 WHERE pt2.part_id = ap.id)
    GROUP BY author_month_id
)
UPDATE post_tag pt
SET part_id = ap.id
FROM nums n
JOIN geom g ON g.author_month_id = n.author_month_id
JOIN author_part ap ON ap.author_month_id = n.author_month_id
                   AND ap.part_no = g.last_no + ceil(n.rn::numeric / g.chunk)::int
WHERE pt.id = n.post_tag_id;
"""


steps = [
    ("users.wrapped_eligible: reset", sql_reset_eligible),
    ("users.wrapped_eligible: mark", sql_mark_eligible),
    ("post_tag", sql_load_post_tag),
    ("author_month", sql_author_month),
    ("author_part", sql_author_part),
    ("post_tag.part_id", sql_part_id),
]


def pre_run():
    with UnitOfWork() as uow:
        for name, sql in steps:
            rows = uow.session.execute(text(sql)).rowcount
            logger.info(f"{name}: {rows} rows")
    logger.success("pre_run done")


if __name__ == "__main__":
    pre_run()
