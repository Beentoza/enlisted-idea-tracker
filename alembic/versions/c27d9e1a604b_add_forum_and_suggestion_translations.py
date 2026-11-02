from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


revision = "c27d9e1a604b"
down_revision = "b132aaf021d6"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("SET LOCAL lock_timeout = '5s'")
    for table in ("users", "topics", "posts"):
        op.add_column(table, sa.Column("forum", sa.Text(), nullable=False, server_default="ru"))
    op.add_column("suggestions", sa.Column("qwen_embedding_en", postgresql.ARRAY(sa.REAL()), nullable=True))
    op.create_table(
        "suggestion_translations",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("suggestion_id", sa.Integer(), nullable=False),
        sa.Column("language", sa.Text(), nullable=False),
        sa.Column("text", sa.Text(), nullable=False),
        sa.Column("model", sa.Text(), nullable=False),
        sa.ForeignKeyConstraint(["suggestion_id"], ["suggestions.id"], name="fk_suggestion_translations_suggestion"),
        sa.UniqueConstraint("suggestion_id", "language", name="uq_suggestion_translations_language"),
    )


def downgrade():
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.drop_table("suggestion_translations")
    op.drop_column("suggestions", "qwen_embedding_en")
    for table in ("posts", "topics", "users"):
        op.drop_column(table, "forum")
