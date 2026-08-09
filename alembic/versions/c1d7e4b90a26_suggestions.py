"""suggestions: идеи, вырезанные из тем раздела предложений

Revision ID: c1d7e4b90a26
Revises: b7c4e0d9a153
Create Date: 2026-08-07 00:00:00.000000

Таблица создаётся ПУСТОЙ, данные в неё кладёт прогон нарезки (шаг 6). Ревизия
ничего существующего не трогает, поэтому на боевой базе безопасна.

FK НА topics.topic_id, А НЕ НА topics.id
    Колонки topics.id не существует: первичный ключ topics — форумный id темы
    от Discourse (BigInteger, не автоинкремент). Тип FK-колонки обязан ему
    соответствовать, иначе ограничение не создастся.

ПОЧЕМУ ПАРА (topic_id, num) УНИКАЛЬНА
    Суррогатный id при перенарезке темы поедет, а пара «тема + номер идеи» —
    нет: по ней идея адресуется в отчётах и перевыводах. Уникальный индекс
    заодно закрывает поиск идей темы, отдельный индекс по topic_id не нужен.

patchnote_ids БЕЗ FK — СОЗНАТЕЛЬНО
    Правки патчнотов пока живут в architect_probe/patch_corpus.json, таблицы под
    них нет, ссылаться не на что. Когда корпус переедет в базу — вешать FK
    (или отдельную таблицу связей) отдельной ревизией.
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision = 'c1d7e4b90a26'
down_revision = 'b7c4e0d9a153'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        'suggestions',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('topic_id', sa.BigInteger(), nullable=False),
        # порядковый номер идеи внутри темы, 1..N
        sa.Column('num', sa.SmallInteger(), nullable=False),
        sa.Column('suggestion', sa.Text(), nullable=False),
        # массив: идею внедряли кусками в разных патчах, кандидатов в пороге
        # держим всех, а не «ближайшего»
        sa.Column('patchnote_ids', postgresql.ARRAY(sa.Integer()), nullable=True),
        # цитата-якорь для проверки; дальше по пайплайну не идёт
        sa.Column('anchor', sa.Text(), nullable=True),
        sa.Column('status', sa.Boolean(), nullable=True),
        # NOT NULL DEFAULT 0 — отбор на перевывод идёт предикатом retries = 0
        sa.Column('retries', sa.SmallInteger(), server_default=sa.text('0'), nullable=False),
        sa.ForeignKeyConstraint(['topic_id'], ['topics.topic_id'],
                                name='fk_suggestions_topic'),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('topic_id', 'num', name='uq_suggestions_topic_num'),
    )


def downgrade() -> None:
    # Таблица своя, чужого ничего не задето — откат просто снимает её вместе
    # с накопленными идеями.
    op.drop_table('suggestions')
