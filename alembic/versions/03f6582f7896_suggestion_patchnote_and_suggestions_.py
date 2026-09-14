"""suggestion_patchnote and suggestions judge state

Revision ID: 03f6582f7896
Revises: 1613aacdeb52
Create Date: 2026-09-14 17:44:38.203087
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


# revision identifiers, used by Alembic.
revision = '03f6582f7896'
down_revision = '1613aacdeb52'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        'suggestion_patchnote',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('suggestion_id', sa.Integer(), nullable=False),
        sa.Column('patchnote_id', sa.Integer(), nullable=False),
        sa.Column('relation', sa.Text(), nullable=False),
        sa.Column('scope', sa.Text(), nullable=False),
        sa.Column('judge_expl', sa.Text(), nullable=False),
        sa.ForeignKeyConstraint(['suggestion_id'], ['suggestions.id'],
                                name='fk_suggestion_patchnote_suggestion'),
        sa.ForeignKeyConstraint(['patchnote_id'], ['patch_notes.id'],
                                name='fk_suggestion_patchnote_patchnote'),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('suggestion_id', 'patchnote_id', name='uq_suggestion_patchnote_pair'),
    )
    op.create_index('ix_suggestion_patchnote_patchnote_id', 'suggestion_patchnote', ['patchnote_id'])

    op.add_column('suggestions', sa.Column('judge_candidate_ids', postgresql.ARRAY(sa.Integer()), nullable=True))
    op.add_column('suggestions', sa.Column('judge_created_at', sa.DateTime(timezone=True), nullable=True))
    op.add_column('suggestions', sa.Column('judge_model', sa.Text(), nullable=True))
    op.add_column('suggestions', sa.Column('judge_status', sa.Boolean(), nullable=True))
    op.add_column('suggestions', sa.Column('judge_retries', sa.SmallInteger(),
                                           server_default=sa.text('0'), nullable=False))
    op.add_column('suggestions', sa.Column('judge_fail_reason', sa.Text(), nullable=True))
    op.create_index('ix_suggestions_judge_model_status', 'suggestions', ['judge_model', 'judge_status'])


def downgrade() -> None:
    op.drop_index('ix_suggestions_judge_model_status', table_name='suggestions')
    op.drop_column('suggestions', 'judge_fail_reason')
    op.drop_column('suggestions', 'judge_retries')
    op.drop_column('suggestions', 'judge_status')
    op.drop_column('suggestions', 'judge_model')
    op.drop_column('suggestions', 'judge_created_at')
    op.drop_column('suggestions', 'judge_candidate_ids')

    op.drop_index('ix_suggestion_patchnote_patchnote_id', table_name='suggestion_patchnote')
    op.drop_table('suggestion_patchnote')
