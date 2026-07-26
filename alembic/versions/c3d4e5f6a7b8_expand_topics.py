"""expand topics: slug, tags, author_id, metrics, status

Раздуваем topics с 4 колонок до полной схемы темы из Discourse:
  - контент: slug (URL), tags (text[]);
  - автор: author_id -> users.id (ВНУТРЕННИЙ id, как posts.author_id);
  - время: last_posted_at;
  - метрики: posts_count, reply_count, like_count, views, participant_count,
    word_count;
  - статус: status ENUM(open/closed/archived) вместо булевых closed/archived,
    плюс ортогональные unlisted (=not visible) и pinned_at.

fancy_title и highest_post_number сознательно НЕ храним (дубль title / избыточно).

Revision ID: c3d4e5f6a7b8
Revises: b2c3d4e5f6a7
Create Date: 2026-07-05
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "c3d4e5f6a7b8"
down_revision = "b2c3d4e5f6a7"
branch_labels = None
depends_on = None

# topics создаётся раньше users (в initial), но users уже существует к этой
# ревизии (add_users), поэтому FK author_id -> users.id вешаем сразу тут.
topic_status = postgresql.ENUM("open", "closed", "archived", name="topic_status")


def upgrade() -> None:
    # Тип ENUM создаём явно: add_column не создаёт его сам при ALTER существующей
    # таблицы. checkfirst — чтобы повторный прогон не падал.
    topic_status.create(op.get_bind(), checkfirst=True)

    op.add_column("topics", sa.Column("slug", sa.Text(), nullable=True))
    op.add_column("topics", sa.Column("tags", postgresql.ARRAY(sa.Text()), nullable=True))
    op.add_column("topics", sa.Column("author_id", sa.Integer(), nullable=True))
    op.add_column("topics", sa.Column("last_posted_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("topics", sa.Column("posts_count", sa.Integer(), nullable=True))
    op.add_column("topics", sa.Column("reply_count", sa.Integer(), nullable=True))
    op.add_column("topics", sa.Column("like_count", sa.Integer(), nullable=True))
    op.add_column("topics", sa.Column("views", sa.Integer(), nullable=True))
    op.add_column("topics", sa.Column("participant_count", sa.Integer(), nullable=True))
    op.add_column("topics", sa.Column("word_count", sa.Integer(), nullable=True))
    op.add_column(
        "topics",
        sa.Column("status", topic_status, nullable=True),
    )
    op.add_column("topics", sa.Column("unlisted", sa.Boolean(), nullable=True))
    op.add_column("topics", sa.Column("pinned_at", sa.DateTime(timezone=True), nullable=True))

    # per-user выборки тем (ядро «wrapped»): topics по автору.
    op.create_index("ix_topics_author_id", "topics", ["author_id"])
    # author_id -> users.id (users уже существует к этой ревизии).
    op.create_foreign_key(
        "fk_topics_author_id_users", "topics", "users", ["author_id"], ["id"]
    )


def downgrade() -> None:
    op.drop_constraint("fk_topics_author_id_users", "topics", type_="foreignkey")
    op.drop_index("ix_topics_author_id", table_name="topics")

    op.drop_column("topics", "pinned_at")
    op.drop_column("topics", "unlisted")
    op.drop_column("topics", "status")
    op.drop_column("topics", "word_count")
    op.drop_column("topics", "participant_count")
    op.drop_column("topics", "views")
    op.drop_column("topics", "like_count")
    op.drop_column("topics", "reply_count")
    op.drop_column("topics", "posts_count")
    op.drop_column("topics", "last_posted_at")
    op.drop_column("topics", "author_id")
    op.drop_column("topics", "tags")
    op.drop_column("topics", "slug")

    topic_status.drop(op.get_bind(), checkfirst=True)
