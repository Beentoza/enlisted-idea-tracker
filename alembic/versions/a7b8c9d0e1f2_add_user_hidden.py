"""add users.hidden — флаг скрытого профиля

Юзер может скрыть профиль на форуме («Hide my public profile and presence»).
У такого /u/{username}.json отдаёт УРЕЗАННЫЙ пейлоад: есть user['profile_hidden']
== True, но НЕТ created_at/last_seen_at. Из-за этого скрытые неотличимы от просто
добавленных юзеров с <30 лайков (у обоих даты пустые). Отдельный троичный флаг
это чинит: NULL = не проверяли, True = скрыт, False = проверен и открыт.

Заполняется тем же проходом, что и даты (enrich_users.py) — один заход в /u/
даёт и то, и другое. Не индексируем (булев флаг, как moderator/admin/staff).

Revision ID: a7b8c9d0e1f2
Revises: f6a7b8c9d0e1
Create Date: 2026-07-07
"""
from alembic import op
import sqlalchemy as sa

revision = "a7b8c9d0e1f2"
down_revision = "f6a7b8c9d0e1"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("users", sa.Column("hidden", sa.Boolean(), nullable=True))


def downgrade() -> None:
    op.drop_column("users", "hidden")
