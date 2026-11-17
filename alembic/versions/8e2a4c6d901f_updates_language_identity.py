from alembic import op
import sqlalchemy as sa


revision = "8e2a4c6d901f"
down_revision = "7a61c9e04b32"
branch_labels = None
depends_on = None


def _drop_links():
    op.drop_constraint("fk_patch_notes_block", "patch_notes", type_="foreignkey")
    op.drop_constraint("fk_patch_notes_update", "patch_notes", type_="foreignkey")
    op.drop_constraint("fk_patch_blocks_update", "patch_blocks", type_="foreignkey")
    op.drop_constraint("uq_patch_blocks_source", "patch_blocks", type_="unique")
    op.drop_constraint("uq_patch_notes_topic_num", "patch_notes", type_="unique")


def _create_links(parent_key, block_key, note_key):
    op.create_unique_constraint("uq_patch_blocks_source", "patch_blocks", [block_key, "source", "source_id"])
    op.create_unique_constraint("uq_patch_notes_topic_num", "patch_notes", [note_key, "num"])
    op.create_foreign_key("fk_patch_blocks_update", "patch_blocks", "updates", [block_key], [parent_key])
    op.create_foreign_key("fk_patch_notes_update", "patch_notes", "updates", [note_key], [parent_key])
    op.create_foreign_key(
        "fk_patch_notes_block", "patch_notes", "patch_blocks",
        [note_key, "source", "source_id"], [block_key, "source", "source_id"],
    )


def upgrade():
    _drop_links()
    op.add_column("updates", sa.Column("id", sa.Integer(), nullable=True))
    op.execute("UPDATE updates SET id = news_id")
    op.alter_column("updates", "id", nullable=False)
    op.add_column("updates", sa.Column("lang", sa.Text(), nullable=False, server_default="ru"))
    op.drop_constraint("updates_pkey", "updates", type_="primary")
    op.create_primary_key("updates_pkey", "updates", ["id"])
    op.execute("CREATE SEQUENCE updates_id_seq OWNED BY updates.id")
    op.execute("ALTER TABLE updates ALTER COLUMN id SET DEFAULT nextval('updates_id_seq')")
    op.execute("SELECT setval('updates_id_seq', COALESCE((SELECT MAX(id) FROM updates), 1), EXISTS (SELECT 1 FROM updates))")
    op.create_unique_constraint("uq_updates_lang_news_id", "updates", ["lang", "news_id"])
    op.create_check_constraint("ck_updates_lang", "updates", "lang IN ('ru', 'en')")
    op.alter_column("patch_blocks", "news_id", new_column_name="update_id")
    op.alter_column("patch_notes", "patchnote_topic_id", new_column_name="update_id")
    _create_links("id", "update_id", "update_id")


def downgrade():
    op.execute("""
        DO $$ BEGIN
            IF EXISTS (SELECT 1 FROM updates WHERE lang <> 'ru') THEN
                RAISE EXCEPTION 'Cannot downgrade while non-Russian updates exist';
            END IF;
        END $$
    """)
    _drop_links()
    op.execute("UPDATE patch_blocks b SET update_id = u.news_id FROM updates u WHERE b.update_id = u.id")
    op.execute("UPDATE patch_notes p SET update_id = u.news_id FROM updates u WHERE p.update_id = u.id")
    op.alter_column("patch_blocks", "update_id", new_column_name="news_id")
    op.alter_column("patch_notes", "update_id", new_column_name="patchnote_topic_id")
    op.drop_constraint("uq_updates_lang_news_id", "updates", type_="unique")
    op.drop_constraint("ck_updates_lang", "updates", type_="check")
    op.drop_constraint("updates_pkey", "updates", type_="primary")
    op.create_primary_key("updates_pkey", "updates", ["news_id"])
    op.drop_column("updates", "id")
    op.drop_column("updates", "lang")
    _create_links("news_id", "news_id", "patchnote_topic_id")
