from alembic import op


revision = "d2e6a14c3a75"
down_revision = "a6c8d21e590b"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("SET LOCAL lock_timeout = '3s'")
    op.execute("""
        DO $$
        BEGIN
            IF EXISTS (
                SELECT 1 FROM suggestions
                WHERE (embedding IS NOT NULL AND
                       cardinality(embedding) + 4 IS DISTINCT FROM octet_length(embedding_i8))
                   OR (qwen_embedding IS NOT NULL AND
                       cardinality(qwen_embedding) + 4 IS DISTINCT FROM octet_length(qwen_embedding_i8))
            ) THEN
                RAISE EXCEPTION 'Missing or invalid packed suggestion embeddings';
            END IF;
        END
        $$
    """)
    op.execute("DROP TRIGGER sync_suggestion_packed_embeddings ON suggestions")
    op.execute("DROP FUNCTION sync_suggestion_packed_embeddings()")
    op.drop_column("suggestions", "embedding")
    op.drop_column("suggestions", "qwen_embedding")


def downgrade():
    raise RuntimeError("Restore the exact REAL[] values from the legacy suggestion embedding archive")
