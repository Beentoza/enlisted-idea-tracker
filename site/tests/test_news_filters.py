import asyncio
from pathlib import Path
import sys
import unittest

from sqlalchemy import create_engine
from sqlalchemy.orm import Session
from starlette.requests import Request

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from database.models import User
from db.queries import get_news_idea_authors, get_news_patchnotes, get_patchnote_idea_rows
from idea_filters import IdeaFilters, idea_filters


class AsyncSessionAdapter:
    def __init__(self, session):
        self.session = session

    async def execute(self, statement):
        return self.session.execute(statement)


class NewsFiltersTests(unittest.TestCase):
    def setUp(self):
        self.engine = create_engine("sqlite://")
        User.__table__.create(self.engine)
        with self.engine.begin() as conn:
            for statement in (
                "CREATE TABLE topics (id INTEGER PRIMARY KEY, author_id INTEGER, forum TEXT, topic_id INTEGER, title TEXT, created_at DATETIME, views INTEGER)",
                "CREATE TABLE suggestions (id INTEGER PRIMARY KEY, topic_id INTEGER, num INTEGER, suggestion TEXT)",
                "CREATE TABLE posts (id INTEGER PRIMARY KEY, topic_id INTEGER, post_number INTEGER, like_count INTEGER)",
                "CREATE TABLE patch_notes (id INTEGER PRIMARY KEY, patchnote_topic_id INTEGER, num INTEGER, source TEXT, source_id TEXT, proof TEXT, patchnote TEXT)",
                "CREATE TABLE suggestion_patchnote (id INTEGER PRIMARY KEY, suggestion_id INTEGER, patchnote_id INTEGER, relation TEXT, scope TEXT)",
                "CREATE TABLE suggestion_candidate (id INTEGER PRIMARY KEY, suggestion_id INTEGER, patchnote_id INTEGER, ce_score REAL)",
                "INSERT INTO patch_notes VALUES (1, 10, 1, 'text', '1', 'quote', 'patch'), (2, 10, 2, 'text', '2', 'plain', 'plain')",
            ):
                conn.exec_driver_sql(statement)
            pairs = [
                ("done", "вровень", 3),
                ("done", "просьба_общая_правка_частная", 3),
                ("near", "правка_общая_просьба_частная", 3),
                ("near", "вровень", 3),
                ("done", "вровень", 2.5),
                ("done", "вровень", None),
                ("done", "вровень", 5),
                ("done", "вровень", 5),
                ("no", "вровень", 5),
            ]
            for i, (relation, scope, score) in enumerate(pairs, 1):
                conn.exec_driver_sql("INSERT INTO topics VALUES (?, ?, 'ru', ?, 'Topic', '2026-01-01', 0)", (i, i, i))
                conn.exec_driver_sql("INSERT INTO suggestions VALUES (?, ?, 1, 'Idea')", (i, i))
                conn.exec_driver_sql("INSERT INTO posts VALUES (?, ?, 1, 0)", (i, i))
                conn.exec_driver_sql("INSERT INTO suggestion_patchnote VALUES (?, ?, 1, ?, ?)", (i, i, relation, scope))
                if score is not None:
                    conn.exec_driver_sql("INSERT INTO suggestion_candidate VALUES (?, ?, 1, ?)", (i, i, score))
        self.session = Session(self.engine)
        for i in range(1, 10):
            self.session.add(User(id=i, user_id=i, forum="ru", username=f"Player{i}", hidden=i == 7, site_hidden=i == 8))
        self.session.commit()
        self.adapter = AsyncSessionAdapter(self.session)

    def tearDown(self):
        self.session.close()
        self.engine.dispose()

    def assert_authors(self, filters, expected):
        counts = asyncio.run(get_news_patchnotes(self.adapter, 10, filters))
        sidebar = asyncio.run(get_news_idea_authors(self.adapter, 10, filters))
        cards = asyncio.run(get_patchnote_idea_rows(self.adapter, 1, filters))
        self.assertEqual([row.authors for row in counts], [len(expected), 0])
        self.assertEqual({row.username for row in sidebar}, {f"Player{i}" for i in expected})
        self.assertEqual({row.author_id for row in cards}, set(expected))

    def test_all_views_use_the_same_buckets_and_threshold(self):
        for show, expected in [([], [1]), (["part"], [1, 2]), (["wide"], [1, 3]), (["near"], [1, 4]), (["part", "wide", "near"], [1, 2, 3, 4])]:
            with self.subTest(show=show):
                self.assert_authors(IdeaFilters(show, 3), expected)
        self.assert_authors(IdeaFilters([], 2.5), [1, 5])
        self.assert_authors(IdeaFilters(["part", "wide", "near"], 5), [])

    def test_unfiltered_callers_keep_existing_counts(self):
        self.assert_authors(None, [1, 5, 6])

    def test_saved_filters_and_explicit_url(self):
        request = Request({"type": "http", "headers": [(b"cookie", b"idea_filters=2.5:part.wide")], "query_string": b""})
        self.assertEqual(idea_filters(request), IdeaFilters(["part", "wide"], 2.5))
        request.scope["query_string"] = b"min_score=5"
        request = Request(request.scope)
        self.assertEqual(idea_filters(request, [], 5), IdeaFilters([], 5))


if __name__ == "__main__":
    unittest.main()
