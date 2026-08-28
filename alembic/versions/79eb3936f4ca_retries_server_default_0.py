"""retries server default 0

Revision ID: 79eb3936f4ca
Revises: 5867313712e0
Create Date: 2026-08-28 14:46:07.042693
"""
from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision = '79eb3936f4ca'
down_revision = '5867313712e0'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("UPDATE updates SET retries = 0 WHERE retries IS NULL")
    op.alter_column("updates", "retries", server_default=sa.text("0"))


def downgrade() -> None:
    op.alter_column("updates", "retries", server_default=None)
