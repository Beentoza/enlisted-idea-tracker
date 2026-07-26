"""drop posts.hidden / posts.deleted_at (не используются)

Поля добавлялись в f6a7b8c9d0e1 вместе с остальным пейлоадом поста, но в анализ
так и не пошли. Убраны из модели → убираются и из базы, чтобы модель и схема не
расходились (иначе autogenerate каждый раз норовит их дропнуть сам).

ВНИМАНИЕ, upgrade НЕОБРАТИМ по данным: downgrade вернёт пустые колонки, а не
значения — они есть только в пейлоаде Discourse и восстанавливаются лишь полным
перекраулом. Перед накатом стоит глянуть, что там вообще есть:
    SELECT count(*) FILTER (WHERE hidden),
           count(*) FILTER (WHERE deleted_at IS NOT NULL) FROM posts;

Revision ID: d0e1f2a3b4c5
Revises: c9d0e1f2a3b4
Create Date: 2026-07-17
"""
from alembic import op
import sqlalchemy as sa

revision = "d0e1f2a3b4c5"
down_revision = "c9d0e1f2a3b4"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.drop_column("posts", "hidden")
    op.drop_column("posts", "deleted_at")


def downgrade() -> None:
    # Только структура: данные не восстанавливаются (см. докстринг).
    op.add_column("posts", sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("posts", sa.Column("hidden", sa.Boolean(), nullable=True))
