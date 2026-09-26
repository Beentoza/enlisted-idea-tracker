"""add users creativity columns

Revision ID: fffaa64b1233
Revises: 50ac68c5ea18
Create Date: 2026-09-17 14:37:00.938292
"""
from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision = 'fffaa64b1233'
down_revision = '50ac68c5ea18'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("users", sa.Column("idea_count", sa.Integer(), nullable=True))
    op.add_column("users", sa.Column("idea_uniqueness", sa.Float(), nullable=True))
    op.add_column("users", sa.Column("creativity_score", sa.SmallInteger(), nullable=True))


def downgrade() -> None:
    op.drop_column("users", "creativity_score")
    op.drop_column("users", "idea_uniqueness")
    op.drop_column("users", "idea_count")
