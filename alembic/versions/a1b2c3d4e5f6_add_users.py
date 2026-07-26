"""add users

Таблица пользователей форума: id, user_id (форумный, unique), username, account.
Плюс FK posts.author_id -> users.id: вешаем здесь, а не в initial, потому что
posts создаётся раньше — на момент initial таблицы users ещё нет.

Revision ID: a1b2c3d4e5f6
Revises: f0a1b2c3d4e5
Create Date: 2026-07-05
"""
from alembic import op
import sqlalchemy as sa

revision = "a1b2c3d4e5f6"
down_revision = "f0a1b2c3d4e5"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "users",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("user_id", sa.BigInteger(), nullable=False),
        sa.Column("username", sa.Text(), nullable=True),
        sa.Column("avatar_template", sa.Text(), nullable=True),
        sa.Column("account", sa.Boolean(), nullable=True),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("user_id"),  # дедуп при перекраулах
    )
    op.create_index("ix_users_user_id", "users", ["user_id"])

    # posts.author_id -> users.id (таблица users теперь существует).
    op.create_foreign_key(
        "fk_posts_author_id_users", "posts", "users", ["author_id"], ["id"]
    )


def downgrade() -> None:
    op.drop_constraint("fk_posts_author_id_users", "posts", type_="foreignkey")
    op.drop_index("ix_users_user_id", table_name="users")
    op.drop_table("users")
