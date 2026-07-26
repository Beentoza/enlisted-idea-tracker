"""add topics.highest_post_number (для оценки удалённых постов)

Discourse отдаёт это поле в каждом ответе /t/{slug}/{id}.json, но краул его
раньше отбрасывал. Номера постов не переиспользуются при удалении, поэтому
(highest_post_number - posts_count) — оценка удалённых/скрытых постов темы.

Revision ID: b8c9d0e1f2a3
Revises: a7b8c9d0e1f2
Create Date: 2026-07-09
"""
from alembic import op
import sqlalchemy as sa

revision = "b8c9d0e1f2a3"
down_revision = "a7b8c9d0e1f2"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("topics", sa.Column("highest_post_number", sa.Integer(), nullable=True))


def downgrade() -> None:
    op.drop_column("topics", "highest_post_number")
