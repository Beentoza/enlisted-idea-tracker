"""add topics.author_user_id (форумный id автора для батч-резолва)

Scratch/durable-колонка под отложенный резолв автора: краул пишет сюда ФОРУМНЫЙ
data['user_id'] (БЕЗ FK — форумный id не обязан существовать в users.id), а проход
resolve_topic_authors переводит его во внутренний topics.author_id (UPDATE ... FROM
users). Индекс — под джойн резолва. author_user_id держим НАВСЕГДА: durable natural
key, позволяет перерезолвить, если юзер завёлся позже.

Revision ID: d4e5f6a7b8c9
Revises: c3d4e5f6a7b8
Create Date: 2026-07-05
"""
from alembic import op
import sqlalchemy as sa

revision = "d4e5f6a7b8c9"
down_revision = "c3d4e5f6a7b8"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("topics", sa.Column("author_user_id", sa.BigInteger(), nullable=True))
    op.create_index("ix_topics_author_user_id", "topics", ["author_user_id"])


def downgrade() -> None:
    op.drop_index("ix_topics_author_user_id", table_name="topics")
    op.drop_column("topics", "author_user_id")
