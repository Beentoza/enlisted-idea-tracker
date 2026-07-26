"""expand posts: cooked/text_clean, reply-резолв, метрики, состояние

- message → cooked (HTML-сырьё; рядом появился text_clean).
- reply_to (BigInt, «форумный id родителя» — которого в пейлоаде НЕТ) убираем;
  вместо него reply_to_post_number (номер в топике, есть в пейлоаде) +
  reply_to_id (внутренний id родителя, self-FK, резолвится проходом).
- author_user_id (форумный id автора) — под тот же отложенный резолв, что topics.
- производные text_clean / quoted_users; updated_at; метрики; правки; состояние.

Всё nullable → ADD COLUMN мгновенный (метаданные), таблицу не переписывает.

Revision ID: f6a7b8c9d0e1
Revises: e5f6a7b8c9d0
Create Date: 2026-07-05
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "f6a7b8c9d0e1"
down_revision = "e5f6a7b8c9d0"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # message → cooked
    op.alter_column("posts", "message", new_column_name="cooked")

    # reply_to (форумного id родителя нет в пейлоаде) → номер + внутренний id
    op.drop_index("ix_posts_reply_to", table_name="posts")
    op.drop_column("posts", "reply_to")
    op.add_column("posts", sa.Column("reply_to_post_number", sa.Integer(), nullable=True))
    op.add_column("posts", sa.Column("reply_to_id", sa.Integer(), nullable=True))
    op.create_index("ix_posts_reply_to_id", "posts", ["reply_to_id"])
    op.create_foreign_key(
        "fk_posts_reply_to_id_posts", "posts", "posts", ["reply_to_id"], ["id"]
    )

    # автор — форумный id под отложенный резолв (author_id уже есть)
    op.add_column("posts", sa.Column("author_user_id", sa.BigInteger(), nullable=True))
    op.create_index("ix_posts_author_user_id", "posts", ["author_user_id"])

    # контент (производные)
    op.add_column("posts", sa.Column("text_clean", sa.Text(), nullable=True))
    op.add_column("posts", sa.Column("quoted_users", postgresql.ARRAY(sa.Text()), nullable=True))

    # время
    op.add_column("posts", sa.Column("updated_at", sa.DateTime(timezone=True), nullable=True))

    # метрики
    op.add_column("posts", sa.Column("reply_count", sa.Integer(), nullable=True))
    op.add_column("posts", sa.Column("quote_count", sa.Integer(), nullable=True))
    op.add_column("posts", sa.Column("reads", sa.Integer(), nullable=True))
    op.add_column("posts", sa.Column("score", sa.Integer(), nullable=True))
    op.add_column("posts", sa.Column("incoming_link_count", sa.Integer(), nullable=True))

    # правки
    op.add_column("posts", sa.Column("version", sa.Integer(), nullable=True))
    op.add_column("posts", sa.Column("edit_reason", sa.Text(), nullable=True))

    # состояние
    op.add_column("posts", sa.Column("post_type", sa.SmallInteger(), nullable=True))
    op.add_column("posts", sa.Column("hidden", sa.Boolean(), nullable=True))
    op.add_column("posts", sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("posts", sa.Column("user_deleted", sa.Boolean(), nullable=True))


def downgrade() -> None:
    op.drop_column("posts", "user_deleted")
    op.drop_column("posts", "deleted_at")
    op.drop_column("posts", "hidden")
    op.drop_column("posts", "post_type")
    op.drop_column("posts", "edit_reason")
    op.drop_column("posts", "version")
    op.drop_column("posts", "incoming_link_count")
    op.drop_column("posts", "score")
    op.drop_column("posts", "reads")
    op.drop_column("posts", "quote_count")
    op.drop_column("posts", "reply_count")
    op.drop_column("posts", "updated_at")
    op.drop_column("posts", "quoted_users")
    op.drop_column("posts", "text_clean")

    op.drop_index("ix_posts_author_user_id", table_name="posts")
    op.drop_column("posts", "author_user_id")

    op.drop_constraint("fk_posts_reply_to_id_posts", "posts", type_="foreignkey")
    op.drop_index("ix_posts_reply_to_id", table_name="posts")
    op.drop_column("posts", "reply_to_id")
    op.drop_column("posts", "reply_to_post_number")
    op.add_column("posts", sa.Column("reply_to", sa.BigInteger(), nullable=True))
    op.create_index("ix_posts_reply_to", "posts", ["reply_to"])

    op.alter_column("posts", "cooked", new_column_name="message")
