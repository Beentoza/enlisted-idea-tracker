"""updated authormonth and post_tag

Revision ID: cf2d07c40187
Revises: ce224ce7a970
Create Date: 2026-07-26 11:44:40.738310
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision = 'cf2d07c40187'
down_revision = 'ce224ce7a970'
branch_labels = None
depends_on = None


def upgrade() -> None:
    # themes: text[] -> jsonb. Прямого каста text[] -> jsonb в Postgres НЕТ
    # (ERROR 42846), а в USING нельзя подзапрос — поэтому идём через временную
    # колонку. Заодно старые темы (просто список строк) получают форму нового
    # промпта [{"id","name"}], где id = позиция в массиве.
    # NULL (ячейка не обработана) остаётся NULL.
    op.add_column('author_month',
                  sa.Column('themes_jsonb', postgresql.JSONB(astext_type=sa.Text()), nullable=True))
    op.execute("""
        UPDATE author_month
        SET themes_jsonb = (
            SELECT jsonb_agg(jsonb_build_object('id', ord, 'name', name) ORDER BY ord)
            FROM unnest(themes) WITH ORDINALITY AS t(name, ord)
        )
        WHERE themes IS NOT NULL
    """)
    op.drop_column('author_month', 'themes')
    op.alter_column('author_month', 'themes_jsonb', new_column_name='themes')

    # привязка поста к теме СВОЕЙ ячейки: theme = id темы (0 = ни к одной),
    # fit = core/related/none
    op.add_column('post_tag', sa.Column('theme', sa.SmallInteger(), nullable=True))
    op.add_column('post_tag', sa.Column('fit', sa.Text(), nullable=True))

    # в post_tag льются только валидные посты фильтра корпуса -> NULL там нет
    # (проверено на 818 306 строках), закрепляем это ограничением
    op.alter_column('post_tag', 'author_id', existing_type=sa.INTEGER(), nullable=False)
    op.alter_column('post_tag', 'text_clean', existing_type=sa.TEXT(), nullable=False)


def downgrade() -> None:
    op.alter_column('post_tag', 'text_clean', existing_type=sa.TEXT(), nullable=True)
    op.alter_column('post_tag', 'author_id', existing_type=sa.INTEGER(), nullable=True)
    op.drop_column('post_tag', 'fit')
    op.drop_column('post_tag', 'theme')

    # обратно в text[]: сохраняем только имена, id теряются — в text[] их не положить
    op.add_column('author_month',
                  sa.Column('themes_arr', postgresql.ARRAY(sa.TEXT()), nullable=True))
    op.execute("""
        UPDATE author_month
        SET themes_arr = (
            SELECT array_agg(e.t->>'name' ORDER BY e.ord)
            FROM jsonb_array_elements(themes) WITH ORDINALITY AS e(t, ord)
        )
        WHERE themes IS NOT NULL AND jsonb_typeof(themes) = 'array'
    """)
    op.drop_column('author_month', 'themes')
    op.alter_column('author_month', 'themes_arr', new_column_name='themes')
