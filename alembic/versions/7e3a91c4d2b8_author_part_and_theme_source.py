"""author_part, post_tag.part_id, theme_source

Нарезка корпуса на части по 300 постов. Три объекта одной ревизией, потому что
они бессмысленны по отдельности: author_part без post_tag.part_id не даёт
разрешить post_tag.theme, а theme_source без author_part не на что ссылаться.

Данные ревизия НЕ трогает: author_part и theme_source создаются пустыми,
post_tag.part_id добавляется как NULL у всех 818 306 строк. Заполняет их
одноразовый планировщик LLM_posts/plan_parts.py.

Revision ID: 7e3a91c4d2b8
Revises: cf2d07c40187
Create Date: 2026-07-31 00:00:00.000000
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision = '7e3a91c4d2b8'
down_revision = 'cf2d07c40187'
branch_labels = None
depends_on = None


def upgrade() -> None:
    # ---- author_part: единица работы листового прохода -------------------
    # id этой таблицы — тот самый cell_id, который уходит в модель.
    op.create_table(
        'author_part',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('author_month_id', sa.Integer(), nullable=False),
        sa.Column('part_no', sa.SmallInteger(), nullable=False),
        sa.Column('part_total', sa.SmallInteger(), nullable=False),
        # границы части для аудита и перевывода: min/max forum_post_id.
        # В рантайме не читаются — посты части берутся по part_id.
        sa.Column('min_post_id', sa.BigInteger(), nullable=False),
        sa.Column('max_post_id', sa.BigInteger(), nullable=False),
        sa.Column('post_count', sa.SmallInteger(), nullable=False),
        sa.Column('tokens_input', sa.Integer(), nullable=False),
        sa.Column('tokens_output', sa.Integer(), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('model', sa.Text(), nullable=True),
        sa.Column('status', sa.Boolean(), nullable=True),
        # NOT NULL DEFAULT 0 — раннер отбирает части предикатом retries = 0.
        sa.Column('retries', sa.SmallInteger(), server_default=sa.text('0'), nullable=False),
        sa.Column('summary', sa.Text(), nullable=True),
        sa.Column('themes', postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.ForeignKeyConstraint(['author_month_id'], ['author_month.id'],
                                name='fk_author_part_author_month'),
        sa.PrimaryKeyConstraint('id'),
        # уникальность пары + индекс под FK-поиск по author_month_id одним объектом
        sa.UniqueConstraint('author_month_id', 'part_no', name='uq_author_part_month_no'),
        # мишень составного FK из theme_source (см. ниже)
        sa.UniqueConstraint('id', 'author_month_id', name='uq_author_part_id_month'),
    )

    # ---- post_tag.part_id ------------------------------------------------
    # nullable: колонка садится на 818 306 существующих строк. NOT NULL ставить
    # нельзя до планировщика; отсутствие NULL проверяется отдельно (--check).
    op.add_column('post_tag', sa.Column('part_id', sa.Integer(), nullable=True))
    # индекс обязателен: по нему collect_posts собирает посты части на 818k строк
    op.create_index('ix_post_tag_part_id', 'post_tag', ['part_id'])
    op.create_foreign_key('fk_post_tag_part', 'post_tag', 'author_part',
                          ['part_id'], ['id'])

    # ---- theme_source: чем reduce склеил тему месяца ---------------------
    # Создаётся ПУСТОЙ и остаётся пустой до reduce-прохода.
    # PK (part_id, part_theme_id) держит инвариант «один ключ части уходит
    # максимум в одну тему месяца» — Гемма нарушила его 6 раз на 14 ячейках.
    op.create_table(
        'theme_source',
        sa.Column('author_month_id', sa.Integer(), nullable=False),
        sa.Column('cell_theme_id', sa.SmallInteger(), nullable=False),
        sa.Column('part_id', sa.Integer(), nullable=False),
        sa.Column('part_theme_id', sa.SmallInteger(), nullable=False),
        sa.ForeignKeyConstraint(['part_id'], ['author_part.id'],
                                name='fk_theme_source_part'),
        # СОСТАВНОЙ FK: часть и ячейка обязаны быть из одной строки author_part.
        # Одноколоночный пропустил бы строку, где part_id от одной ячейки, а
        # author_month_id от другой. Отдельный FK на author_month не нужен —
        # этот его накрывает.
        sa.ForeignKeyConstraint(['part_id', 'author_month_id'],
                                ['author_part.id', 'author_part.author_month_id'],
                                name='fk_theme_source_part_month'),
        sa.PrimaryKeyConstraint('part_id', 'part_theme_id',
                                name='pk_theme_source'),
    )
    op.create_index('ix_theme_source_cell_theme', 'theme_source',
                    ['author_month_id', 'cell_theme_id'])


def downgrade() -> None:
    # ВНИМАНИЕ: откат стирает работу планировщика (part_id у 818 306 строк).
    # Данные author_month и post_tag.tag/theme/fit не затрагиваются.
    op.drop_index('ix_theme_source_cell_theme', table_name='theme_source')
    op.drop_table('theme_source')

    op.drop_constraint('fk_post_tag_part', 'post_tag', type_='foreignkey')
    op.drop_index('ix_post_tag_part_id', table_name='post_tag')
    op.drop_column('post_tag', 'part_id')

    op.drop_table('author_part')
