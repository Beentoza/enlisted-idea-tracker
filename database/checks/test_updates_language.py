import asyncio
from datetime import datetime, timezone
import importlib.util
import os
from pathlib import Path
import sys
import unittest
import uuid

from alembic.migration import MigrationContext
from alembic.operations import Operations
from sqlalchemy import create_engine, select, text
from sqlalchemy.orm import Session

from database.base import Base
from database.models import PatchBlock, PatchNote, Suggestion, SuggestionCandidate, Topic, Update, User
from database.db_functions import db_patchnote, db_suggestion, db_update
import constants


ROOT = Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location(
    "updates_language_migration", ROOT / "alembic/versions/8e2a4c6d901f_updates_language_identity.py",
)
migration = importlib.util.module_from_spec(spec)
spec.loader.exec_module(migration)


class AsyncAdapter:
    def __init__(self, session):
        self.session = session

    async def execute(self, statement, parameters=None):
        return self.session.execute(statement, parameters or {})


@unittest.skipUnless(os.environ.get("FORUM_TEST_PG_URL"), "Set FORUM_TEST_PG_URL to a disposable PostgreSQL database")
class UpdatesLanguageTests(unittest.TestCase):
    def setUp(self):
        self.engine = create_engine(os.environ["FORUM_TEST_PG_URL"])
        self.connection = self.engine.connect()
        self.transaction = self.connection.begin()
        self.addCleanup(self.engine.dispose)
        self.addCleanup(self.connection.close)
        self.addCleanup(self.transaction.rollback)
        schema = "test_updates_" + uuid.uuid4().hex
        self.connection.exec_driver_sql(f"CREATE SCHEMA {schema}")
        self.connection.exec_driver_sql(f"SET LOCAL search_path TO {schema}")
        for ddl in (
            "CREATE TABLE updates (news_id INTEGER PRIMARY KEY, title TEXT NOT NULL, text TEXT NOT NULL, "
            "site_tag TEXT, our_tag TEXT, images JSONB NOT NULL DEFAULT '[]'::jsonb, published_at TIMESTAMPTZ NOT NULL, "
            "status BOOLEAN, retries SMALLINT DEFAULT 0, took_at TIMESTAMPTZ)",
            "CREATE TABLE patch_blocks (id SERIAL PRIMARY KEY, news_id INTEGER NOT NULL, source TEXT NOT NULL, "
            "source_id TEXT NOT NULL, verdict TEXT NOT NULL, note TEXT, body TEXT, "
            "CONSTRAINT fk_patch_blocks_update FOREIGN KEY (news_id) REFERENCES updates(news_id), "
            "CONSTRAINT uq_patch_blocks_source UNIQUE(news_id,source,source_id))",
            "CREATE TABLE patch_notes (id SERIAL PRIMARY KEY, patchnote_topic_id INTEGER NOT NULL, num SMALLINT NOT NULL, "
            "source TEXT NOT NULL, source_id TEXT NOT NULL, proof TEXT NOT NULL, type TEXT NOT NULL, scope TEXT, "
            "change TEXT NOT NULL, patchnote TEXT NOT NULL, flag TEXT, embedding REAL[], qwen_embedding REAL[], "
            "checked BOOLEAN NOT NULL DEFAULT false, "
            "CONSTRAINT fk_patch_notes_update FOREIGN KEY(patchnote_topic_id) REFERENCES updates(news_id), "
            "CONSTRAINT fk_patch_notes_block FOREIGN KEY(patchnote_topic_id,source,source_id) "
            "REFERENCES patch_blocks(news_id,source,source_id), "
            "CONSTRAINT uq_patch_notes_topic_num UNIQUE(patchnote_topic_id,num))",
            "INSERT INTO updates(news_id,title,text,published_at,status) VALUES (10,'RU','RU body','2026-02-01',true)",
            "INSERT INTO patch_blocks(news_id,source,source_id,verdict,body) VALUES (10,'text','b1','edit','RU body')",
            "INSERT INTO patch_notes(patchnote_topic_id,num,source,source_id,proof,type,change,patchnote) "
            "VALUES (10,1,'text','b1','RU body','feature','RU change','RU change')",
        ):
            self.connection.exec_driver_sql(ddl)
        self.run_migration(migration.upgrade)
        Base.metadata.create_all(self.connection)
        self.session = Session(bind=self.connection)
        self.addCleanup(self.session.close)
        self.adapter = AsyncAdapter(self.session)

    def run_migration(self, function):
        with Operations.context(MigrationContext.configure(self.connection)):
            function()

    def add_en(self):
        asyncio.run(db_update.add_update(
            self.adapter, 10, "EN", "EN body", "2026-03-01", lang="en",
        ))
        row = self.session.execute(select(Update).where(Update.lang == "en")).scalar_one()
        row.our_tag = constants.PATCH_TAG
        self.session.flush()
        return row

    def test_migration_preserves_existing_ids_content_and_links(self):
        row = self.session.get(Update, 10)
        self.assertEqual((row.news_id, row.lang, row.title, row.status), (10, "ru", "RU", True))
        self.assertEqual(self.session.execute(select(PatchNote.update_id)).scalar_one(), 10)
        self.assertEqual(self.session.execute(select(PatchBlock.update_id)).scalar_one(), 10)

    def test_same_external_id_has_independent_upserts_and_crawl_progress(self):
        en = self.add_en()
        self.assertGreater(en.id, 10)
        asyncio.run(db_update.add_update(self.adapter, 10, "EN refreshed", "EN new", "2026-03-01", lang="en"))
        self.session.expire_all()
        self.assertEqual(self.session.get(Update, 10).title, "RU")
        self.assertEqual(self.session.get(Update, en.id).title, "EN refreshed")
        self.assertEqual(asyncio.run(db_update.get_stored_news_ids(self.adapter, "ru")), {10})
        self.assertEqual(asyncio.run(db_update.get_stored_news_ids(self.adapter, "en")), {10})
        self.assertIsNone(asyncio.run(db_patchnote.get_topic(self.adapter, "ru")))
        self.assertEqual(asyncio.run(db_patchnote.get_topic(self.adapter, "en")).id, en.id)

    def test_cut_storage_is_independent_for_each_language(self):
        en = self.add_en()
        blocks = [{"source": "text", "source_id": "b1", "verdict": "edit", "note": None, "body": "EN body"}]
        notes = [{"source": "text", "source_id": "b1", "proof": "EN body", "type": "feature",
                  "scope": "", "change": "EN change", "text": "EN change", "flag": None}]
        asyncio.run(db_patchnote.successful_patchnote(self.adapter, en.id, blocks, notes))
        rows = self.session.execute(select(PatchNote).order_by(PatchNote.id)).scalars().all()
        self.assertEqual([(r.update_id, r.patchnote) for r in rows], [(10, "RU change"), (en.id, "EN change")])

    def test_judge_skips_foreign_language_candidates(self):
        en = self.add_en()
        self.session.add_all([
            User(id=1, user_id=1, forum="ru"), User(id=2, user_id=1, forum="en"),
            Topic(id=1, topic_id=100, forum="ru", author_id=1),
            Topic(id=100, topic_id=200, forum="en", author_id=2),
        ])
        self.session.flush()
        self.session.add_all([
            Suggestion(id=1, topic_id=1, num=1, suggestion="RU idea", last_checked_at="2026-01-01"),
            Suggestion(id=2, topic_id=100, num=1, suggestion="EN idea", last_checked_at="2026-01-01"),
        ])
        self.session.flush()
        self.session.add_all([
            SuggestionCandidate(suggestion_id=1, patchnote_id=1, ce_score=5),
            SuggestionCandidate(suggestion_id=2, patchnote_id=1, ce_score=5),
        ])
        self.session.flush()
        self.assertEqual(asyncio.run(db_suggestion.get_suggestion_for_judge(self.adapter, "ru")).id, 1)
        self.assertIsNone(asyncio.run(db_suggestion.get_suggestion_for_judge(self.adapter, "en")))
        self.assertEqual(asyncio.run(db_suggestion.get_judge_candidates(self.adapter, 2, "en")), [])

    def test_late_matching_reads_only_requested_language(self):
        en = self.add_en()
        self.assertEqual([r.id for r in asyncio.run(db_patchnote.get_patchnotes_for_late_matching(
            self.adapter, datetime(2026, 1, 1, tzinfo=timezone.utc), lang="ru",
        ))], [1])
        self.assertEqual(asyncio.run(db_patchnote.get_patchnotes_for_late_matching(
            self.adapter, datetime(2026, 1, 1, tzinfo=timezone.utc), lang="en",
        )), [])

    def test_matching_ideas_and_boundaries_are_independent(self):
        ru_date = datetime(2026, 1, 1, tzinfo=timezone.utc)
        en_date = datetime(2026, 1, 2, tzinfo=timezone.utc)
        self.session.add_all([
            Topic(id=1, topic_id=100, forum="ru", category_id=12, created_at=ru_date, cut_status=True),
            Topic(id=2, topic_id=100, forum="en", category_id=8, created_at=en_date, cut_status=True),
        ])
        self.session.flush()
        self.session.add_all([
            Suggestion(id=i, topic_id=i, num=1, suggestion=lang, last_checked_at=ru_date,
                       embedding=[1.0], qwen_embedding=[1.0], cut_late=True)
            for i, lang in [(1, "ru"), (2, "en")]
        ])
        self.session.flush()
        for lang, expected_id, expected_date in [("ru", 1, ru_date), ("en", 2, en_date)]:
            with self.subTest(lang=lang):
                self.assertEqual([r.id for r in asyncio.run(db_suggestion.get_suggestions_for_matching(
                    self.adapter, lang=lang,
                ))], [expected_id])
                self.assertEqual([r.id for r in asyncio.run(db_suggestion.get_late_suggestions_for_matching(
                    self.adapter, lang=lang,
                ))], [expected_id])
                self.assertEqual(asyncio.run(db_suggestion.get_last_data_checked_suggestion(
                    self.adapter, lang=lang,
                )), expected_date)

    def test_site_lists_and_resolves_language_versions_independently(self):
        sys.path.insert(0, str(ROOT / "site"))
        from db.queries import get_achievement_counts, get_update, get_updates_page
        en = self.add_en()
        self.connection.exec_driver_sql(
            f"INSERT INTO patch_blocks(update_id,source,source_id,verdict) VALUES ({en.id},'text','b1','edit')",
        )
        self.connection.exec_driver_sql(
            f"INSERT INTO patch_notes(update_id,num,source,source_id,proof,type,change,patchnote) "
            f"VALUES ({en.id},1,'text','b1','EN','feature','EN','EN')",
        )
        for lang, expected in [("ru", "RU"), ("en", "EN")]:
            with self.subTest(lang=lang):
                rows, total = asyncio.run(get_updates_page(self.adapter, None, 0, 20, lang=lang))
                self.assertEqual(total, 1)
                self.assertEqual([(r.news_id, r.lang, r.title) for r in rows], [(10, lang, expected)])
                self.assertEqual(asyncio.run(get_update(self.adapter, 10, lang=lang)).title, expected)
                counts = asyncio.run(get_achievement_counts(self.adapter, lang=lang))
                self.assertEqual((counts.updates, counts.patchnotes), (1, 1))

    def test_downgrade_restores_external_ids_after_new_ru_crawl(self):
        asyncio.run(db_update.add_update(self.adapter, 500, "New RU", "body", "2026-03-01", lang="ru"))
        new_id = self.session.execute(select(Update.id).where(Update.news_id == 500)).scalar_one()
        self.connection.exec_driver_sql(
            f"INSERT INTO patch_blocks(update_id,source,source_id,verdict) VALUES ({new_id},'text','b1','edit')",
        )
        self.connection.exec_driver_sql(
            f"INSERT INTO patch_notes(update_id,num,source,source_id,proof,type,change,patchnote) "
            f"VALUES ({new_id},1,'text','b1','new','feature','new','new')",
        )
        self.session.close()
        self.run_migration(migration.downgrade)
        self.assertEqual(self.connection.execute(text("SELECT news_id FROM updates ORDER BY news_id")).scalars().all(), [10, 500])
        self.assertEqual(self.connection.execute(text("SELECT patchnote_topic_id FROM patch_notes ORDER BY id")).scalars().all(), [10, 500])

    def test_downgrade_refuses_to_remove_english_data(self):
        self.add_en()
        with self.assertRaisesRegex(Exception, "non-Russian updates"):
            with self.connection.begin_nested():
                self.run_migration(migration.downgrade)


if __name__ == "__main__":
    unittest.main()
