"""author_month unique author_id, year_month

Revision ID: 2f707a9750ed
Revises: e1e32efb167d
Create Date: 2026-10-17 13:00:00.000000
"""
from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision = '2f707a9750ed'
down_revision = 'e1e32efb167d'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_unique_constraint("uq_author_year_month_id", "author_month", ["author_id", "year_month"])


def downgrade() -> None:
    op.drop_constraint("uq_author_year_month_id", "author_month", type_="unique")
