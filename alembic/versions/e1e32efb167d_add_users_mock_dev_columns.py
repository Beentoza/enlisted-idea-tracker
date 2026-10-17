"""add users mock_dev columns

Revision ID: e1e32efb167d
Revises: fffaa64b1233
Create Date: 2026-10-02 19:42:47.477457
"""
from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision = 'e1e32efb167d'
down_revision = 'fffaa64b1233'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("users", sa.Column("mock_dev_share", sa.Float(), nullable=True))
    op.add_column("users", sa.Column("mock_dev_score", sa.SmallInteger(), nullable=True))


def downgrade() -> None:
    op.drop_column("users", "mock_dev_score")
    op.drop_column("users", "mock_dev_share")
