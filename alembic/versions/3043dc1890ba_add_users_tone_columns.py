"""add users tone columns

Revision ID: 3043dc1890ba
Revises: 03f6582f7896
Create Date: 2026-09-17 13:47:45.862177
"""
from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision = '3043dc1890ba'
down_revision = '03f6582f7896'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("users", sa.Column("harsh_share", sa.Float(), nullable=True))
    op.add_column("users", sa.Column("friendly_share", sa.Float(), nullable=True))
    op.add_column("users", sa.Column("harsh_score", sa.SmallInteger(), nullable=True))
    op.add_column("users", sa.Column("friendly_score", sa.SmallInteger(), nullable=True))


def downgrade() -> None:
    op.drop_column("users", "friendly_score")
    op.drop_column("users", "harsh_score")
    op.drop_column("users", "friendly_share")
    op.drop_column("users", "harsh_share")
