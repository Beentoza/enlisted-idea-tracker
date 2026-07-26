"""initial topics + posts

Первая ревизия. Схема сырья ЗАКРЫТА (две таблицы). created_at timezone-aware
сразу — чтобы не мигрировать 1.6М строк потом. topics создаётся раньше posts:
posts.topic_id ссылается на topics.topic_id.

Revision ID: f0a1b2c3d4e5
Revises:
Create Date: 2026-07-05
"""
from alembic import op
import sqlalchemy as sa

revision = "f0a1b2c3d4e5"
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "topics",
        sa.Column("topic_id", sa.BigInteger(), nullable=False),  # форумный id, НЕ autoincrement
        sa.Column("title", sa.Text(), nullable=True),
        sa.Column("category_id", sa.Integer(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=True),
        sa.PrimaryKeyConstraint("topic_id"),
    )
    op.create_index("ix_topics_category_id", "topics", ["category_id"])

    op.create_table(
        "posts",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("topic_id", sa.BigInteger(), nullable=False),
        sa.Column("author_id", sa.Integer(), nullable=True),  # FK на users.id вешается в миграции add_users
        sa.Column("message", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("forum_post_id", sa.BigInteger(), nullable=False),
        sa.Column("post_number", sa.Integer(), nullable=True),
        sa.Column("reply_to", sa.BigInteger(), nullable=True),
        sa.Column("like_count", sa.Integer(), nullable=False),
        sa.ForeignKeyConstraint(["topic_id"], ["topics.topic_id"]),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("forum_post_id"),  # дедуп при перекраулах
    )
    op.create_index("ix_posts_topic_id", "posts", ["topic_id"])
    op.create_index("ix_posts_author_id", "posts", ["author_id"])
    op.create_index("ix_posts_created_at", "posts", ["created_at"])
    op.create_index("ix_posts_reply_to", "posts", ["reply_to"])
    op.create_index("ix_posts_topic_post_number", "posts", ["topic_id", "post_number"])
    op.create_index("ix_posts_author_created", "posts", ["author_id", "created_at"])


def downgrade() -> None:
    op.drop_index("ix_posts_author_created", table_name="posts")
    op.drop_index("ix_posts_topic_post_number", table_name="posts")
    op.drop_index("ix_posts_reply_to", table_name="posts")
    op.drop_index("ix_posts_created_at", table_name="posts")
    op.drop_index("ix_posts_author_id", table_name="posts")
    op.drop_index("ix_posts_topic_id", table_name="posts")
    op.drop_table("posts")
    op.drop_index("ix_topics_category_id", table_name="topics")
    op.drop_table("topics")
