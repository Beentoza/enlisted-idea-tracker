"""enrich users: roles, group, title, trust_level, игровые id

Профильные (динамичные, но привязанные к профилю, не к посту) поля юзера. Идут
«бесплатно» из пейлоада поста и/или /u/{username}.json. gaijin_id — durable id
игрока (у всех), индексируем под поиск; PixelStorm_id — только у некоторых.

Revision ID: e5f6a7b8c9d0
Revises: d4e5f6a7b8c9
Create Date: 2026-07-05
"""
from alembic import op
import sqlalchemy as sa

revision = "e5f6a7b8c9d0"
down_revision = "d4e5f6a7b8c9"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("users", sa.Column("moderator", sa.Boolean(), nullable=True))
    op.add_column("users", sa.Column("admin", sa.Boolean(), nullable=True))
    op.add_column("users", sa.Column("staff", sa.Boolean(), nullable=True))
    op.add_column("users", sa.Column("primary_group_name", sa.Text(), nullable=True))
    op.add_column("users", sa.Column("user_title", sa.Text(), nullable=True))
    op.add_column("users", sa.Column("trust_level", sa.SmallInteger(), nullable=True))
    op.add_column("users", sa.Column("gaijin_id", sa.Text(), nullable=True))
    op.add_column("users", sa.Column("pixelstorm_id", sa.Text(), nullable=True))
    op.create_index("ix_users_gaijin_id", "users", ["gaijin_id"])


def downgrade() -> None:
    op.drop_index("ix_users_gaijin_id", table_name="users")
    op.drop_column("users", "pixelstorm_id")
    op.drop_column("users", "gaijin_id")
    op.drop_column("users", "trust_level")
    op.drop_column("users", "user_title")
    op.drop_column("users", "primary_group_name")
    op.drop_column("users", "staff")
    op.drop_column("users", "admin")
    op.drop_column("users", "moderator")
