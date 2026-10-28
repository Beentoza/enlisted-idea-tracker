"""posts cleanup: post_tag merged into posts, author_id dropped, unused columns and tables removed

Revision ID: d4a7f1c9e2b6
Revises: 9c3e5a7b1d42
Create Date: 2026-10-28 18:00:00.000000
"""
from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision = 'd4a7f1c9e2b6'
down_revision = '9c3e5a7b1d42'
branch_labels = None
depends_on = None


NEW_VIEW_SQL = """
CREATE MATERIALIZED VIEW user_month_stats AS
WITH eligible AS (
    SELECT id, user_id FROM users WHERE wrapped_eligible
),
post_stats AS (
    SELECT e.id AS user_id,
           date_trunc('month', p.created_at AT TIME ZONE 'UTC')::date AS month,
           count(*) AS posts,
           count(*) FILTER (WHERE p.post_number > 1) AS replies,
           coalesce(sum(p.like_count) FILTER (WHERE p.post_number > 1), 0) AS reply_likes,
           coalesce(sum(p.like_count), 0) AS likes
    FROM posts p
    JOIN eligible e ON e.user_id = p.author_user_id
    GROUP BY 1, 2
),
topic_stats AS (
    SELECT e.id AS user_id,
           date_trunc('month', t.created_at AT TIME ZONE 'UTC')::date AS month,
           count(*) AS topics
    FROM topics t
    JOIN eligible e ON e.user_id = t.author_user_id
    GROUP BY 1, 2
),
tone_stats AS (
    SELECT e.id AS user_id,
           date_trunc('month', p.created_at AT TIME ZONE 'UTC')::date AS month,
           count(*) FILTER (WHERE p.tag IN ('friendly', 'deescalate')) AS kind_posts,
           count(*) AS tagged_posts
    FROM posts p
    JOIN eligible e ON e.user_id = p.author_user_id
    WHERE p.tag IS NOT NULL
    GROUP BY 1, 2
)
SELECT user_id,
       month,
       coalesce(posts, 0)::int AS posts,
       coalesce(topics, 0)::int AS topics,
       coalesce(kind_posts, 0)::int AS kind_posts,
       coalesce(tagged_posts, 0)::int AS tagged_posts,
       coalesce(replies, 0)::int AS replies,
       coalesce(reply_likes, 0)::int AS reply_likes,
       coalesce(likes, 0)::int AS likes
FROM post_stats
FULL JOIN topic_stats USING (user_id, month)
FULL JOIN tone_stats USING (user_id, month)
"""


def upgrade() -> None:
    op.execute("DROP MATERIALIZED VIEW user_month_stats")

    op.drop_constraint("fk_posts_reply_to_id_posts", "posts", type_="foreignkey")
    op.execute("DELETE FROM post_tag WHERE forum_post_id IN (SELECT forum_post_id FROM posts WHERE post_type <> 1)")
    op.execute("DELETE FROM posts WHERE post_type <> 1")

    op.add_column("posts", sa.Column("part_id", sa.Integer(), nullable=True))
    op.add_column("posts", sa.Column("tag", sa.Text(), nullable=True))
    op.add_column("posts", sa.Column("theme", sa.SmallInteger(), nullable=True))
    op.add_column("posts", sa.Column("fit", sa.Text(), nullable=True))
    op.execute("""
        UPDATE posts p
        SET part_id = pt.part_id, tag = pt.tag, theme = pt.theme, fit = pt.fit
        FROM post_tag pt
        WHERE pt.forum_post_id = p.forum_post_id
    """)
    op.create_foreign_key("fk_posts_part", "posts", "author_part", ["part_id"], ["id"])
    op.create_index("ix_posts_part_id", "posts", ["part_id"])

    op.drop_table("post_tag")
    op.drop_table("theme_source")
    op.drop_table("post_hostility")
    op.drop_constraint("uq_author_part_id_month", "author_part", type_="unique")

    op.drop_index("ix_posts_author_created", "posts")
    for column in ("author_id", "reply_to_id", "quoted_users", "updated_at", "reply_count", "quote_count",
                   "score", "incoming_link_count", "edit_reason", "post_type", "user_deleted"):
        op.drop_column("posts", column)
    op.create_index("ix_posts_author_created", "posts", ["author_user_id", "created_at"])

    op.drop_column("topics", "author_id")

    for column in ("trust_level", "moderator", "admin", "staff", "user_title", "gaijin_id", "username_lower"):
        op.drop_column("users", column)

    op.execute(NEW_VIEW_SQL)
    op.create_index("ux_user_month_stats_user_month", "user_month_stats", ["user_id", "month"], unique=True)


def downgrade() -> None:
    raise NotImplementedError("dropped columns and post_tag can't be rebuilt, restore from the pre-migration dump")
