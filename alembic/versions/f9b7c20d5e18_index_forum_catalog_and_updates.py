from alembic import op
import sqlalchemy as sa


revision = "f9b7c20d5e18"
down_revision = "d2e6a14c3a75"
branch_labels = None
depends_on = None


def upgrade():
    with op.get_context().autocommit_block():
        op.create_index(
            "ix_posts_en_author_catalog",
            "posts",
            ["author_id"],
            postgresql_include=["created_at", "like_count"],
            postgresql_where=sa.text("forum = 'en' AND author_id IS NOT NULL"),
            postgresql_concurrently=True,
        )
        op.create_index(
            "ix_updates_lang_latest",
            "updates",
            ["lang", sa.text("published_at DESC"), sa.text("news_id DESC")],
            postgresql_concurrently=True,
        )


def downgrade():
    with op.get_context().autocommit_block():
        op.drop_index("ix_updates_lang_latest", table_name="updates", postgresql_concurrently=True)
        op.drop_index("ix_posts_en_author_catalog", table_name="posts", postgresql_concurrently=True)
