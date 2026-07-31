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

DOWNGRADE — PASS, И ЭТО НЕ КАПИТУЛЯЦИЯ
    Прежний downgrade возвращал NOT NULL на created_at/model и smallint на
    char_sum. На заполненной базе это невозможно: 8 576 ячеек с created_at NULL,
    1 449 ячеек с char_sum > 32 767 (максимум 624 100).

    Беда была не в том, что он падал сам по себе, а в том, ГДЕ он падал. Ревизия
    стоит ВЫШЕ нарезки 7e3a91c4d2b8, то есть лежит на пути отката нарезки:
    `alembic downgrade cf2d07c40187` начинал с неё, валился на «smallint out of
    range» и уносил транзакцию целиком. Снять нарезку с боевой базы было нельзя
    вообще — притом что сама нарезка откатывается прекрасно.

    Замерено на клоне СХЕМЫ боевой (pg_dump --schema-only, одна ячейка в боевой
    форме: created_at NULL, model NULL, char_sum 624100, + одна часть + один пост
    с part_id):

        как было           downgrade cf2d07c40187 -> УПАЛО, author_part на месте
        downgrade = pass   downgrade cf2d07c40187 -> ПРОШЛО, author_part снят
        контроль на ПУСТОМ author_month -> проходило и без правки
                           => падение вызывали именно ДАННЫЕ, не схема

    Почему pass — правильный инверс, а не заглушка: на любой заполненной базе
    upgrade() этой ревизии — NO-OP (см. выше, DROP NOT NULL на уже nullable и
    TYPE integer на уже integer ничего не делают). Инверс no-op — тоже no-op.
    Прежний downgrade не был инверсом upgrade(): он пытался установить состояние,
    которого на боевой базе не существовало никогда, — миграции его не создавали,
    его создала ручная правка мимо alembic, которую эта ревизия и узаконивает.

    ЧЕГО ЗДЕСЬ СОЗНАТЕЛЬНО НЕ СДЕЛАНО: не переставлена сама ревизия (вариант
    «перевесить дренаж под нарезку»). Он выглядит симметричнее, но проверку не
    проходит: дренаж при этом не уходит с пути к cf2d07c40187, а едет ниже по
    нему, и `downgrade cf2d07c40187` падает ровно так же (замерено). Он чинит
    только `downgrade -1`. Плюс он переписывает down_revision уже запушенных
    ревизий. Если когда-нибудь понадобится именно `-1` в значении «снять
    нарезку» — перевешивать надо ВМЕСТЕ с этим pass, а не вместо него.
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
    # NO-OP СОЗНАТЕЛЬНО — обоснование в докстринге модуля.
    # Состояние до этой ревизии (created_at/model NOT NULL, char_sum smallint)
    # на заполненной базе недостижимо, возврата к нему нет. Ревизия обязана
    # пропускать откат сквозь себя, иначе она блокирует откат нарезки.
    pass
