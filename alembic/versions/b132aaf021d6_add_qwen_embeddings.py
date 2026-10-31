"""Store Qwen vectors independently from FRIDA.

Revision ID: b132aaf021d6
Revises: 08ec538ff59e
"""

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "b132aaf021d6"
down_revision = "08ec538ff59e"
branch_labels = None
depends_on = None


def upgrade():
    for table in ("suggestions", "patch_notes"):
        op.add_column(table, sa.Column("qwen_embedding", postgresql.ARRAY(sa.REAL()), nullable=True))


def downgrade():
    for table in ("patch_notes", "suggestions"):
        op.drop_column(table, "qwen_embedding")
