"""add users.wrapped_eligible (отбор кандидатов на Wrapped-профиль)

Вердикт отбора: >=300 постов ИЛИ >=50 созданных тем за всё время. Троичное,
как hidden: NULL = отбор ещё не гоняли. Проставляется отдельным проходом, не
краулом — это замороженный снимок списка, под который идёт LLM-прогон Wrapped.

Индекса нет сознательно: в users ~6.4k строк, выборку кандидатов планировщик
возьмёт seq scan'ом, индекс тут только место занял бы.

Revision ID: c9d0e1f2a3b4
Revises: b8c9d0e1f2a3
Create Date: 2026-07-17
"""
from alembic import op
import sqlalchemy as sa

revision = "c9d0e1f2a3b4"
down_revision = "b8c9d0e1f2a3"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("users", sa.Column("wrapped_eligible", sa.Boolean(), nullable=True))
    op.add_column(
        "users",
        sa.Column("wrapped_checked_at", sa.DateTime(timezone=True), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("users", "wrapped_checked_at")
    op.drop_column("users", "wrapped_eligible")
