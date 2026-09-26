"""add users activity columns

Revision ID: 50ac68c5ea18
Revises: 3043dc1890ba
Create Date: 2026-09-17 13:56:38.102028
"""
from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision = '50ac68c5ea18'
down_revision = '3043dc1890ba'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("users", sa.Column("topic_count", sa.Integer(), nullable=True))
    op.add_column("users", sa.Column("post_count", sa.Integer(), nullable=True))
    op.add_column("users", sa.Column("likes_per_post", sa.Float(), nullable=True))
    op.add_column("users", sa.Column("topic_score", sa.SmallInteger(), nullable=True))
    op.add_column("users", sa.Column("post_score", sa.SmallInteger(), nullable=True))
    op.add_column("users", sa.Column("like_score", sa.SmallInteger(), nullable=True))


def downgrade() -> None:
    op.drop_column("users", "like_score")
    op.drop_column("users", "post_score")
    op.drop_column("users", "topic_score")
    op.drop_column("users", "likes_per_post")
    op.drop_column("users", "post_count")
    op.drop_column("users", "topic_count")
