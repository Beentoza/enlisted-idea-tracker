from alembic import op
import sqlalchemy as sa


revision = "d38a2f7b905c"
down_revision = "ce7b4a2d108f"
branch_labels = None
depends_on = None


OLD_STATS_SQL = """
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

NEW_STATS_SQL = """
CREATE MATERIALIZED VIEW user_month_stats AS
WITH eligible AS (
    SELECT id FROM users WHERE wrapped_eligible AND forum = 'ru'
),
post_stats AS (
    SELECT e.id AS user_id,
           date_trunc('month', p.created_at AT TIME ZONE 'UTC')::date AS month,
           count(*) AS posts,
           count(*) FILTER (WHERE p.post_number > 1) AS replies,
           coalesce(sum(p.like_count) FILTER (WHERE p.post_number > 1), 0) AS reply_likes,
           coalesce(sum(p.like_count), 0) AS likes
    FROM posts p
    JOIN eligible e ON e.id = p.author_id
    GROUP BY 1, 2
),
topic_stats AS (
    SELECT e.id AS user_id,
           date_trunc('month', t.created_at AT TIME ZONE 'UTC')::date AS month,
           count(*) AS topics
    FROM topics t
    JOIN eligible e ON e.id = t.author_id
    GROUP BY 1, 2
),
tone_stats AS (
    SELECT e.id AS user_id,
           date_trunc('month', p.created_at AT TIME ZONE 'UTC')::date AS month,
           count(*) FILTER (WHERE p.tag IN ('friendly', 'deescalate')) AS kind_posts,
           count(*) AS tagged_posts
    FROM posts p
    JOIN eligible e ON e.id = p.author_id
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


def _replace_stats(sql):
    op.execute("DROP MATERIALIZED VIEW user_month_stats")
    op.execute(sql)
    op.create_index("ux_user_month_stats_user_month", "user_month_stats", ["user_id", "month"], unique=True)


def upgrade():
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.execute("SET LOCAL statement_timeout = '180s'")
    op.execute("ANALYZE users (forum, user_id, wrapped_eligible)")
    op.execute("LOCK TABLE users, topics, posts, suggestions IN ACCESS EXCLUSIVE MODE")
    bind = op.get_bind()
    if bind.execute(sa.text("SELECT EXISTS(SELECT 1 FROM topics WHERE forum <> 'ru')")).scalar():
        raise RuntimeError("Existing topic references require an exclusively RU corpus before migration")
    for table in ("topics", "posts"):
        if bind.execute(sa.text(f"SELECT count(*) FROM {table} t JOIN users u ON u.forum = t.forum AND u.user_id = t.author_user_id WHERE t.author_id IS DISTINCT FROM u.id")).scalar():
            raise RuntimeError("Fill internal author IDs in batches before applying the identity migration")
    op.add_column("topics", sa.Column("id", sa.BigInteger(), nullable=True))
    op.execute("UPDATE topics SET id = topic_id")
    op.execute("CREATE SEQUENCE topics_id_seq OWNED BY topics.id")
    op.execute("SELECT setval('topics_id_seq', COALESCE((SELECT max(id) FROM topics), 1), EXISTS(SELECT 1 FROM topics))")
    op.alter_column("topics", "id", nullable=False, server_default=sa.text("nextval('topics_id_seq'::regclass)"))
    op.drop_constraint("posts_topic_id_fkey", "posts", type_="foreignkey")
    op.drop_constraint("fk_suggestions_topic", "suggestions", type_="foreignkey")
    op.drop_constraint("topics_pkey", "topics", type_="primary")
    op.create_primary_key("topics_pkey", "topics", ["id"])
    op.create_unique_constraint("uq_topics_forum_topic_id", "topics", ["forum", "topic_id"])
    op.create_unique_constraint("uq_topics_identity", "topics", ["id", "forum"])
    op.drop_index("ix_users_user_id", table_name="users")
    op.create_index("ix_users_user_id", "users", ["user_id"])
    op.create_unique_constraint("uq_users_forum_user_id", "users", ["forum", "user_id"])
    op.create_unique_constraint("uq_users_identity", "users", ["id", "forum", "user_id"])
    op.drop_constraint("posts_forum_post_id_key", "posts", type_="unique")
    op.create_unique_constraint("uq_posts_forum_post_id", "posts", ["forum", "forum_post_id"])
    for table in ("topics", "posts"):
        op.create_index(f"ix_{table}_author_id", table, ["author_id"])
        op.create_foreign_key(f"fk_{table}_author_identity", table, "users",
                              ["author_id", "forum", "author_user_id"], ["id", "forum", "user_id"])
    op.create_foreign_key("fk_posts_topic_identity", "posts", "topics", ["topic_id", "forum"], ["id", "forum"])
    op.create_foreign_key("fk_suggestions_topic", "suggestions", "topics", ["topic_id"], ["id"])
    _replace_stats(NEW_STATS_SQL)


def downgrade():
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.execute("SET LOCAL statement_timeout = '180s'")
    op.execute("LOCK TABLE users, topics, posts, suggestions IN ACCESS EXCLUSIVE MODE")
    bind = op.get_bind()
    for table in ("users", "topics", "posts"):
        if bind.execute(sa.text(f"SELECT EXISTS(SELECT 1 FROM {table} WHERE forum <> 'ru')")).scalar():
            raise RuntimeError("Cannot downgrade a multi-forum corpus to globally unique source IDs")
    op.execute("DROP MATERIALIZED VIEW user_month_stats")
    op.drop_constraint("fk_posts_topic_identity", "posts", type_="foreignkey")
    op.drop_constraint("fk_suggestions_topic", "suggestions", type_="foreignkey")
    op.drop_constraint("uq_suggestions_topic_num", "suggestions", type_="unique")
    op.execute("UPDATE posts p SET topic_id = t.topic_id FROM topics t WHERE p.topic_id = t.id AND p.topic_id IS DISTINCT FROM t.topic_id")
    op.execute("UPDATE suggestions s SET topic_id = t.topic_id FROM topics t WHERE s.topic_id = t.id AND s.topic_id IS DISTINCT FROM t.topic_id")
    op.create_unique_constraint("uq_suggestions_topic_num", "suggestions", ["topic_id", "num"])
    for table in ("posts", "topics"):
        op.drop_constraint(f"fk_{table}_author_identity", table, type_="foreignkey")
        op.drop_index(f"ix_{table}_author_id", table_name=table)
    op.drop_constraint("uq_posts_forum_post_id", "posts", type_="unique")
    op.create_unique_constraint("posts_forum_post_id_key", "posts", ["forum_post_id"])
    op.drop_constraint("uq_users_identity", "users", type_="unique")
    op.drop_constraint("uq_users_forum_user_id", "users", type_="unique")
    op.drop_index("ix_users_user_id", table_name="users")
    op.create_index("ix_users_user_id", "users", ["user_id"], unique=True)
    op.drop_constraint("uq_topics_identity", "topics", type_="unique")
    op.drop_constraint("uq_topics_forum_topic_id", "topics", type_="unique")
    op.drop_constraint("topics_pkey", "topics", type_="primary")
    op.create_primary_key("topics_pkey", "topics", ["topic_id"])
    op.drop_column("topics", "id")
    op.create_foreign_key("posts_topic_id_fkey", "posts", "topics", ["topic_id"], ["topic_id"])
    op.create_foreign_key("fk_suggestions_topic", "suggestions", "topics", ["topic_id"], ["topic_id"])
    op.execute(OLD_STATS_SQL)
    op.create_index("ux_user_month_stats_user_month", "user_month_stats", ["user_id", "month"], unique=True)
