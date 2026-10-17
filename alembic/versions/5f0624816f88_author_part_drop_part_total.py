"""author_part drop part_total

Revision ID: 5f0624816f88
Revises: 2f707a9750ed
Create Date: 2026-10-17 13:10:00.000000
"""
from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision = '5f0624816f88'
down_revision = '2f707a9750ed'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.drop_column("author_part", "part_total")


def downgrade() -> None:
    op.add_column("author_part", sa.Column("part_total", sa.SmallInteger(), nullable=True))
    op.execute("""
        UPDATE author_part ap
        SET part_total = m.total
        FROM (SELECT author_month_id, max(part_no) AS total
              FROM author_part GROUP BY author_month_id) m
        WHERE m.author_month_id = ap.author_month_id
    """)
    op.alter_column("author_part", "part_total", nullable=False)
