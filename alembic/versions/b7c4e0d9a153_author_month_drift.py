"""author_month: догоняет схему, разошедшуюся с миграциями (char_sum, created_at, model)

Revision ID: b7c4e0d9a153
Revises: 7e3a91c4d2b8
Create Date: 2026-07-31 19:15:00.000000

ЗАЧЕМ ОТДЕЛЬНАЯ РЕВИЗИЯ, А НЕ ПРАВКА СТАРОЙ
    Три колонки `author_month` правились в боевой базе руками, мимо alembic.
    Цепочка от 0822ab36faf8 их не знает, поэтому база, поднятая с нуля, до этой
    ревизии отличалась от боевой и от моделей:

        колонка      | миграции давали | боевая и модель
        created_at   | NOT NULL        | nullable   (8 576 ячеек из 8 622 = NULL)
        model        | NOT NULL        | nullable   (8 576 ячеек = NULL)
        char_sum     | smallint        | integer    (max 624 100, 1 449 ячеек > 32 767)

    Это не косметика: на чистой машине краулер не смог бы записать ни одной
    ячейки — NOT NULL отбил бы вставку, а smallint переполнился бы на 1 449
    ячейках («smallint out of range»). Правка старой ревизии тут не годится:
    боевые машины её уже прошли, повторно она не выполнится.

НА БОЕВЫХ БАЗАХ ЭТО NO-OP
    DROP NOT NULL на уже nullable-колонке и TYPE integer на уже integer молча
    ничего не делают. Ревизия нужна ради машины, поднятой с нуля.

DOWNGRADE ТЕОРЕТИЧЕСКИЙ
    На заполненной базе он упадёт — и обязан: вернуть NOT NULL поверх 8 576
    NULL и smallint поверх 624 100 нельзя. Оставлен ради симметрии цепочки.
"""
from alembic import op
import sqlalchemy as sa

# revision identifiers, used by Alembic.
revision = 'b7c4e0d9a153'
down_revision = '7e3a91c4d2b8'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.alter_column('author_month', 'created_at',
                    existing_type=sa.DateTime(timezone=True), nullable=True)
    op.alter_column('author_month', 'model',
                    existing_type=sa.TEXT(), nullable=True)
    op.alter_column('author_month', 'char_sum',
                    existing_type=sa.SMALLINT(), type_=sa.Integer(),
                    existing_nullable=True)


def downgrade() -> None:
    op.alter_column('author_month', 'char_sum',
                    existing_type=sa.Integer(), type_=sa.SMALLINT(),
                    existing_nullable=True)
    op.alter_column('author_month', 'model',
                    existing_type=sa.TEXT(), nullable=False)
    op.alter_column('author_month', 'created_at',
                    existing_type=sa.DateTime(timezone=True), nullable=False)
