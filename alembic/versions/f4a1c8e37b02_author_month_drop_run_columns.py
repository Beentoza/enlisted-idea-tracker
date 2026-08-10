"""author_month: снять колонки прогона — выход модели живёт на author_part

Revision ID: f4a1c8e37b02
Revises: d2e8a1f37b54
Create Date: 2026-08-10 00:00:00.000000

СНИМАЕТСЯ 9 КОЛОНОК, ДАННЫХ ТЕРЯЕТСЯ 0
    Замер на боевой 10.08.2026, 8 622 ячейки:
      created_at, model, status, retries, summary, themes — заполнено 0;
      char_sum, tokens_input, tokens_output — заполнено 8 622, но все три
      считаются из post_tag (см. downgrade).

    Остаются id, author_id, year_month, post_count: по ним плановик режет
    ячейку и по ним стоит проверка «части покрывают ячейку ровно».

DOWNGRADE ВОССТАНАВЛИВАЕТ СОСТОЯНИЕ, А НЕ ТОЛЬКО СХЕМУ
    Шесть пустых колонок возвращаются как NULL — ровно тем, чем были.
    char_sum и tokens_* пересчитываются формулой из
    recalc_author_month_tokens.sql, потому что суммой частей их не собрать:
    у одночастных ячеек sum(part.tokens) = am.tokens (7 939 из 7 939), у
    многочастных не совпало ни разу (0 из 683) — каждая часть тащит свои
    маркеры и свои +172 на выход.

    Пересчёт идёт от post_tag, а не от author_part, поэтому downgrade проходит
    и ниже нарезки 7e3a91c4d2b8, когда author_part уже снят. to_regclass —
    страховка от ещё более глубокого отката, где нет и post_tag: без неё
    ревизия валилась бы на пути отката чужой миграции (так уже было с
    b7c4e0d9a153).

    Порядок колонок downgrade не восстанавливает: add_column дописывает в
    конец. На запросы не влияет, но md5 по am::text после отката будет другим.
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision = 'f4a1c8e37b02'
down_revision = 'd2e8a1f37b54'
branch_labels = None
depends_on = None


# char/3.267 — чистый текст, +10.46/пост — маркеры [post_id], 28.6/пост + 172 —
# выход. Дословно из recalc_author_month_tokens.sql (замер 07-23), теми же
# числами считает плановик.
RECALC = """
    UPDATE author_month am
    SET char_sum      = s.chars,
        tokens_input  = round(s.chars / 3.267 + 10.46 * s.n)::int,
        tokens_output = round(28.6 * s.n + 172)::int
    FROM (
        SELECT pt.author_id,
               date_trunc('month', pt.created_at)::date AS ym,
               count(*)                                 AS n,
               sum(length(pt.text_clean))               AS chars
        FROM post_tag pt
        GROUP BY 1, 2
    ) s
    WHERE s.author_id = am.author_id
      AND s.ym        = am.year_month
"""


def upgrade() -> None:
    op.drop_column('author_month', 'themes')
    op.drop_column('author_month', 'summary')
    op.drop_column('author_month', 'retries')
    op.drop_column('author_month', 'tokens_output')
    op.drop_column('author_month', 'tokens_input')
    op.drop_column('author_month', 'status')
    op.drop_column('author_month', 'model')
    op.drop_column('author_month', 'char_sum')
    op.drop_column('author_month', 'created_at')


def downgrade() -> None:
    op.add_column('author_month',
                  sa.Column('created_at', sa.DateTime(timezone=True), nullable=True))
    op.add_column('author_month', sa.Column('char_sum', sa.Integer(), nullable=True))
    op.add_column('author_month', sa.Column('model', sa.Text(), nullable=True))
    op.add_column('author_month', sa.Column('status', sa.Boolean(), nullable=True))
    op.add_column('author_month', sa.Column('tokens_input', sa.Integer(), nullable=True))
    op.add_column('author_month', sa.Column('tokens_output', sa.Integer(), nullable=True))
    op.add_column('author_month', sa.Column('retries', sa.SmallInteger(), nullable=True))
    op.add_column('author_month', sa.Column('summary', sa.Text(), nullable=True))
    op.add_column('author_month',
                  sa.Column('themes', postgresql.JSONB(astext_type=sa.Text()), nullable=True))

    conn = op.get_bind()
    if conn.execute(sa.text("SELECT to_regclass('public.post_tag')")).scalar() is not None:
        conn.execute(sa.text(RECALC))
