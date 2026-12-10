import asyncio
from datetime import datetime
from pathlib import Path
import sys
import unittest
from unittest.mock import AsyncMock, patch

from sqlalchemy import create_engine
from sqlalchemy.orm import Session

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from database.models import User
from db.queries import _load_catalog_totals, get_players_page, pick_random_player
from player_filters import PlayerFilters
from services.cache import catalog_cache
from test_news_filters import AsyncSessionAdapter


class CatalogTests(unittest.TestCase):
    def setUp(self):
        catalog_cache.clear()
        self.engine = create_engine("sqlite://")
        with self.engine.connect() as conn:
            conn.connection.driver_connection.create_collation(
                "und-x-icu", lambda a, b: (a.casefold() > b.casefold()) - (a.casefold() < b.casefold())
            )
        User.__table__.create(self.engine)
        self.session = Session(self.engine)
        self.session.add_all([
            User(id=i, user_id=i, forum="ru", username=name, site_hidden=False,
                 created_at=datetime(2026, 1, i) if i != 2 else None)
            for i, name in enumerate(("Alpha", "Beta", "Gamma"), 1)
        ])
        self.session.commit()
        self.adapter = AsyncSessionAdapter(self.session)
        self.loader = AsyncMock(return_value={
            1: dict(posts=20, topics=2, likes=10, ideas=1),
            2: dict(posts=30, topics=3, likes=20, ideas=2),
            3: dict(posts=20, topics=4, likes=30, ideas=3),
        })
        self.patcher = patch("db.queries._load_catalog_totals", self.loader)
        self.patcher.start()
        self.filters = PlayerFilters(None, None, None, None)

    def tearDown(self):
        self.patcher.stop()
        catalog_cache.clear()
        self.session.close()
        self.engine.dispose()

    def page(self, sort="posts", descending=True, offset=0, limit=25, filters=None):
        rows, total = asyncio.run(get_players_page(
            self.adapter, filters or self.filters, sort, descending, offset, limit
        ))
        return [row.username for row in rows], total

    def test_pagination_filters_ties_and_out_of_range_count(self):
        self.assertEqual(self.page(limit=2), (["Beta", "Alpha"], 3))
        self.assertEqual(self.page(offset=2), (["Gamma"], 3))
        self.assertEqual(self.page(offset=20), ([], 3))
        self.assertEqual(self.page(filters=PlayerFilters(20, 25, 20, 2)), (["Gamma"], 1))
        self.assertEqual(self.page(filters=PlayerFilters(40, None, None, None)), ([], 0))
        self.loader.assert_awaited_once()

    def test_dates_always_put_missing_last_and_names_sort_both_ways(self):
        self.assertEqual(self.page("registered", True)[0], ["Gamma", "Alpha", "Beta"])
        self.assertEqual(self.page("registered", False)[0], ["Alpha", "Gamma", "Beta"])
        self.assertEqual(self.page("name", True)[0], ["Gamma", "Beta", "Alpha"])
        self.assertEqual(self.page("name", False)[0], ["Alpha", "Beta", "Gamma"])

    def test_site_visibility_is_live_and_forum_privacy_does_not_affect_catalog(self):
        self.page()
        self.session.get(User, 2).site_hidden = True
        self.session.get(User, 3).hidden = True
        self.session.commit()
        self.assertEqual(self.page(), (["Alpha", "Gamma"], 2))
        gamma_only = PlayerFilters(None, None, None, 3)
        self.assertEqual(asyncio.run(pick_random_player(self.adapter, gamma_only)), "Gamma")
        self.session.get(User, 2).site_hidden = False
        self.session.commit()
        self.assertEqual(self.page(), (["Beta", "Alpha", "Gamma"], 3))
        self.loader.assert_awaited_once()

    def test_snapshot_aggregates_months_and_deduplicates_patch_lines(self):
        # Exercise the actual loader SQL too: repeated ideas/lines in one update
        # must agree with profile counts, and unrelated users must not enter the cache.
        with self.engine.begin() as conn:
            for sql in (
                "CREATE TABLE topics (id INTEGER PRIMARY KEY, author_id INTEGER, forum TEXT)",
                "CREATE TABLE suggestions (id INTEGER PRIMARY KEY, topic_id INTEGER)",
                "CREATE TABLE suggestion_patchnote (id INTEGER PRIMARY KEY, suggestion_id INTEGER, patchnote_id INTEGER, relation TEXT, scope TEXT)",
                "CREATE TABLE patch_notes (id INTEGER PRIMARY KEY, update_id INTEGER, num INTEGER)",
                "CREATE TABLE updates (id INTEGER PRIMARY KEY, lang TEXT)",
                "CREATE TABLE user_month_stats (user_id INTEGER, posts INTEGER, topics INTEGER, likes INTEGER)",
                "INSERT INTO topics VALUES (1, 1, 'ru'), (2, 2, 'ru'), (3, 3, 'ru')",
                "INSERT INTO suggestions VALUES (1, 1), (2, 1), (3, 2), (4, 3)",
                "INSERT INTO updates VALUES (10, 'ru'), (11, 'ru'), (12, 'en')",
                "INSERT INTO patch_notes VALUES (1, 10, 1), (2, 10, 2), (3, 11, 1), (4, 12, 1)",
                "INSERT INTO suggestion_patchnote VALUES (1, 1, 1, 'done', 'вровень'), (2, 1, 2, 'done', 'вровень'), (3, 2, 1, 'done', 'вровень'), (4, 2, 3, 'done', 'вровень'), (5, 3, 1, 'near', 'вровень'), (6, 4, 1, 'no', 'вровень')",
                "INSERT INTO suggestion_patchnote SELECT 7, 1, 4, relation, scope FROM suggestion_patchnote WHERE id = 1",
                "INSERT INTO user_month_stats VALUES (1, 10, 1, 3), (1, 20, 2, 4), (3, 999, 999, 999)",
            ):
                conn.exec_driver_sql(sql)
        totals = asyncio.run(_load_catalog_totals(self.adapter))
        self.assertEqual(totals, {
            1: dict(posts=30, topics=3, likes=7, ideas=2),
            2: dict(posts=0, topics=0, likes=0, ideas=0),
        })

    def test_english_snapshot_counts_all_posts_and_topics_for_eligible_players(self):
        self.session.get(User, 1).forum = "en"
        self.session.get(User, 2).forum = "en"
        self.session.commit()
        with self.engine.begin() as conn:
            for sql in (
                "CREATE TABLE posts (author_id INTEGER, forum TEXT, like_count INTEGER)",
                "CREATE TABLE topics (id INTEGER PRIMARY KEY, author_id INTEGER, forum TEXT)",
                "CREATE TABLE suggestions (id INTEGER PRIMARY KEY, topic_id INTEGER)",
                "CREATE TABLE suggestion_patchnote (suggestion_id INTEGER, patchnote_id INTEGER, relation TEXT, scope TEXT)",
                "CREATE TABLE patch_notes (id INTEGER PRIMARY KEY, update_id INTEGER, num INTEGER)",
                "CREATE TABLE updates (id INTEGER PRIMARY KEY, lang TEXT)",
                "INSERT INTO posts VALUES (1, 'en', 2), (1, 'en', 5), (1, 'ru', 99), (2, 'en', 10), (NULL, 'en', 9)",
                "INSERT INTO topics VALUES (1, 1, 'en'), (2, 1, 'en'), (3, 2, 'en')",
                "INSERT INTO suggestions VALUES (1, 1)",
                "INSERT INTO updates VALUES (10, 'en')",
                "INSERT INTO patch_notes VALUES (1, 10, 1)",
                "INSERT INTO suggestion_patchnote VALUES (1, 1, 'done', 'вровень')",
            ):
                conn.exec_driver_sql(sql)
        totals = asyncio.run(_load_catalog_totals(self.adapter, "en"))
        self.assertEqual(totals, {1: dict(posts=2, topics=2, likes=7, ideas=1)})


if __name__ == "__main__":
    unittest.main()
