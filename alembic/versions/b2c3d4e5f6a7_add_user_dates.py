"""add user dates: created_at + last_seen_at

Даты из профиля /u/{username}.json (user.created_at, user.last_seen_at).
Храним timezone-aware (TIMESTAMP WITH TIME ZONE), чтобы фильтровать/сортировать
по дате штатным SQL. Обе индексируем: created_at — сортировка «ветерана»,
last_seen_at — фильтр «живой».

Revision ID: b2c3d4e5f6a7
Revises: a1b2c3d4e5f6
Create Date: 2026-07-05
"""
from alembic import op
import sqlalchemy as sa

revision = "b2c3d4e5f6a7"
down_revision = "a1b2c3d4e5f6"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("users", sa.Column("created_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("users", sa.Column("last_seen_at", sa.DateTime(timezone=True), nullable=True))
    op.create_index("ix_users_created_at", "users", ["created_at"])
    op.create_index("ix_users_last_seen_at", "users", ["last_seen_at"])


def downgrade() -> None:
    op.drop_index("ix_users_last_seen_at", table_name="users")
    op.drop_index("ix_users_created_at", table_name="users")
    op.drop_column("users", "last_seen_at")
    op.drop_column("users", "created_at")
