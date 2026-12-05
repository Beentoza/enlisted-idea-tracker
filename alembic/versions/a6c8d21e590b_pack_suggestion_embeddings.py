from alembic import op
import sqlalchemy as sa


revision = "a6c8d21e590b"
down_revision = "8e2a4c6d901f"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("SET LOCAL lock_timeout = '3s'")
    op.add_column("suggestions", sa.Column("embedding_i8", sa.LargeBinary(), nullable=True))
    op.add_column("suggestions", sa.Column("qwen_embedding_i8", sa.LargeBinary(), nullable=True))
    op.execute("""
        CREATE FUNCTION pack_suggestion_embedding(vector real[]) RETURNS bytea
        LANGUAGE sql IMMUTABLE STRICT PARALLEL SAFE AS $$
            SELECT float4send(scale) || decode(COALESCE((
                SELECT string_agg(
                    lpad(to_hex(CASE WHEN scale = 0 THEN 0
                        ELSE greatest(-127, least(127, round(
                            ((value::double precision / scale)::real)::double precision
                        )::integer)) & 255 END), 2, '0'),
                    '' ORDER BY position
                )
                FROM unnest(vector) WITH ORDINALITY AS coordinates(value, position)
            ), ''), 'hex')
            FROM (
                SELECT (COALESCE(max(abs(value)), 0)::double precision / 127)::real AS scale
                FROM unnest(vector) AS coordinates(value)
            ) AS range
        $$
    """)
    op.execute("""
        CREATE FUNCTION sync_suggestion_packed_embeddings() RETURNS trigger
        LANGUAGE plpgsql AS $$
        BEGIN
            IF TG_OP = 'INSERT' THEN
                NEW.embedding_i8 := pack_suggestion_embedding(NEW.embedding);
                NEW.qwen_embedding_i8 := pack_suggestion_embedding(NEW.qwen_embedding);
            ELSE
                IF NEW.embedding IS DISTINCT FROM OLD.embedding OR
                   (NEW.embedding IS NOT NULL AND NEW.embedding_i8 IS NULL) THEN
                    NEW.embedding_i8 := pack_suggestion_embedding(NEW.embedding);
                END IF;
                IF NEW.qwen_embedding IS DISTINCT FROM OLD.qwen_embedding OR
                   (NEW.qwen_embedding IS NOT NULL AND NEW.qwen_embedding_i8 IS NULL) THEN
                    NEW.qwen_embedding_i8 := pack_suggestion_embedding(NEW.qwen_embedding);
                END IF;
            END IF;
            RETURN NEW;
        END
        $$
    """)
    op.execute("""
        CREATE TRIGGER sync_suggestion_packed_embeddings
        BEFORE INSERT OR UPDATE OF embedding, qwen_embedding ON suggestions
        FOR EACH ROW EXECUTE FUNCTION sync_suggestion_packed_embeddings()
    """)


def downgrade():
    op.execute("SET LOCAL lock_timeout = '3s'")
    op.execute("DROP TRIGGER sync_suggestion_packed_embeddings ON suggestions")
    op.execute("DROP FUNCTION sync_suggestion_packed_embeddings()")
    op.execute("DROP FUNCTION pack_suggestion_embedding(real[])")
    op.drop_column("suggestions", "qwen_embedding_i8")
    op.drop_column("suggestions", "embedding_i8")
