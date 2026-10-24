"""one database: suggestion_candidate, topics.cut_*, suggestions.last_checked_at, updates.published_at timestamptz

Revision ID: 9c3e5a7b1d42
Revises: 5f0624816f88
Create Date: 2026-10-23 18:00:00.000000
"""
from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision = '9c3e5a7b1d42'
down_revision = '5f0624816f88'
branch_labels = None
depends_on = None


def _has_table(name):
    return sa.inspect(op.get_bind()).has_table(name)


def upgrade() -> None:
    if not _has_table("pair_votes"):
        op.create_table(
            "pair_votes",
            sa.Column("id", sa.BigInteger(), primary_key=True),
            sa.Column("suggestion_id", sa.Integer(), nullable=False),
            sa.Column("patchnote_id", sa.Integer(), nullable=False),
            sa.Column("visitor_id", sa.UUID(), nullable=False),
            sa.Column("correct", sa.Boolean(), nullable=False),
            sa.Column("voted_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
            sa.UniqueConstraint("suggestion_id", "patchnote_id", "visitor_id"),
        )
    op.execute("DROP TABLE IF EXISTS alembic_version_site")

    op.create_table(
        "suggestion_candidate",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("suggestion_id", sa.Integer(),
                  sa.ForeignKey("suggestions.id", name="fk_suggestion_candidate_suggestion"), nullable=False),
        sa.Column("patchnote_id", sa.Integer(),
                  sa.ForeignKey("patch_notes.id", name="fk_suggestion_candidate_patchnote"), nullable=False),
        sa.Column("ce_score", sa.REAL(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.UniqueConstraint("suggestion_id", "patchnote_id", name="uq_suggestion_patchnote_candidates_pair"),
    )

    op.add_column("topics", sa.Column("cut_tokens_input", sa.Integer(), nullable=True))
    op.add_column("topics", sa.Column("cut_tokens_output", sa.Integer(), nullable=True))
    op.add_column("topics", sa.Column("cut_started_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("topics", sa.Column("cut_model", sa.Text(), nullable=True))
    op.add_column("topics", sa.Column("cut_status", sa.Boolean(), nullable=True))
    op.add_column("topics", sa.Column("cut_retries", sa.SmallInteger(), server_default=sa.text("0"), nullable=False))
    op.add_column("topics", sa.Column("cut_fail_reason", sa.Text(), nullable=True))
    op.add_column("topics", sa.Column("cut_dropped_ideas", sa.SmallInteger(), server_default=sa.text("0"),
                                      nullable=False))
    if _has_table("cut_topics"):
        op.execute("""
            UPDATE topics t
            SET cut_started_at    = c.created_at,
                cut_model         = c.model,
                cut_status        = c.status,
                cut_retries       = c.retries,
                cut_fail_reason   = c.fail_reason,
                cut_dropped_ideas = c.dropped_ideas
            FROM cut_topics c
            WHERE c.topic_id = t.topic_id
        """)
        op.drop_table("cut_topics")

    op.add_column("suggestions", sa.Column("last_checked_at", sa.DateTime(timezone=True), nullable=True))
    op.execute("""
        UPDATE suggestions s
        SET last_checked_at = t.created_at
        FROM topics t
        WHERE t.topic_id = s.topic_id
    """)
    op.alter_column("suggestions", "last_checked_at", nullable=False)
    op.drop_column("suggestions", "judge_candidate_ids")

    op.alter_column("updates", "published_at", type_=sa.DateTime(timezone=True),
                    existing_nullable=False,
                    postgresql_using="(published_at + time '17:00') AT TIME ZONE 'Europe/Moscow'")


def downgrade() -> None:
    raise NotImplementedError("cut_topics state can't be rebuilt from topics, restore from the pre-migration dump")
