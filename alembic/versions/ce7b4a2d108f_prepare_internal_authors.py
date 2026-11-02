from alembic import op
import sqlalchemy as sa


revision = "ce7b4a2d108f"
down_revision = "c27d9e1a604b"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("SET LOCAL lock_timeout = '5s'")
    for table in ("topics", "posts"):
        op.add_column(table, sa.Column("author_id", sa.Integer(), nullable=True))


def downgrade():
    op.execute("SET LOCAL lock_timeout = '5s'")
    for table in ("posts", "topics"):
        op.drop_column(table, "author_id")
