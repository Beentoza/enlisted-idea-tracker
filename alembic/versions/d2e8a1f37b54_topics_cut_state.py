"""topics: состояние нарезки на предложения (cut_model / cut_started_at / cut_status / cut_retries)

Revision ID: d2e8a1f37b54
Revises: c1d7e4b90a26
Create Date: 2026-08-07 00:00:00.000000

ПОЧЕМУ СОСТОЯНИЕ НА ТЕМЕ, А НЕ В suggestions
    Единица работы нарезки — ТЕМА, а строка suggestions — идея. У провалившейся
    темы идей нет вовсе, значит записать «запрос не удался, retries+1» в
    suggestions физически некуда. Плюс без состояния на теме неразличимы
    «разобрана, просьб не нашлось» и «ещё не бралась» — обе дают ноль строк.

ПОЧЕМУ НЕТ ЗНАЧЕНИЯ in_progress
    Три состояния собираются из пары колонок, как у author_part: свободна
    (cut_model IS NULL), в работе (cut_model IS NOT NULL AND cut_status IS NULL),
    закрыта (cut_status IS NOT NULL). Четвёртое — «висит дольше таймаута» — даёт
    cut_started_at, и вот его статус-строкой не выразить: она не отличает живой
    запрос от процесса, умершего посреди него, и такая тема залипла бы навсегда.
    От двух раннеров на одной теме спасает не значение статуса, а захват
    (SELECT ... FOR UPDATE SKIP LOCKED + UPDATE застолбления в одной транзакции).

ПОЧЕМУ cut_started_at, А НЕ created_at
    Имя created_at у topics занято датой создания темы на форуме. Одноимённая
    колонка «когда ушла в модель» рядом с ней читалась бы как та же сущность.

БЕЗОПАСНО ДЛЯ КРАУЛА
    db_topic.add_topic перечисляет поля явно, cut_* нет ни в values, ни в set_
    ON CONFLICT — перекраул темы состояние нарезки не затирает.

NOT NULL НА cut_retries СТАВИТСЯ СРАЗУ
    Колонка садится на 37 012 существующих строк, но с server_default=0 Postgres
    заполняет их этим значением в том же ALTER, отдельного бэкфилла не нужно.
"""
from alembic import op
import sqlalchemy as sa

# revision identifiers, used by Alembic.
revision = 'd2e8a1f37b54'
down_revision = 'c1d7e4b90a26'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column('topics', sa.Column('cut_model', sa.Text(), nullable=True))
    op.add_column('topics', sa.Column('cut_started_at', sa.DateTime(timezone=True), nullable=True))
    op.add_column('topics', sa.Column('cut_status', sa.Boolean(), nullable=True))
    op.add_column('topics', sa.Column('cut_retries', sa.SmallInteger(),
                                      server_default=sa.text('0'), nullable=False))


def downgrade() -> None:
    # Откат стирает состояние прохода, но не сами идеи: suggestions живёт
    # отдельной ревизией и здесь не затрагивается.
    op.drop_column('topics', 'cut_retries')
    op.drop_column('topics', 'cut_status')
    op.drop_column('topics', 'cut_started_at')
    op.drop_column('topics', 'cut_model')
