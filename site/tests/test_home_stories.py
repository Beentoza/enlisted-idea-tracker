import asyncio
import unittest
import test_news_filters as fixtures
from db.queries import get_home_stories


class HomeStoriesTests(unittest.TestCase):
    setUp = fixtures.NewsFiltersTests.setUp
    tearDown = fixtures.NewsFiltersTests.tearDown

    def prepare(self):
        self.session.connection().exec_driver_sql(
            'CREATE TABLE updates (id INTEGER PRIMARY KEY, news_id INTEGER, title TEXT, published_at DATETIME, lang TEXT)'
        )
        self.session.connection().exec_driver_sql(
            "INSERT INTO updates VALUES (10, 100, 'Older', '2026-01-02', 'ru'), (20, 200, 'Latest', '2026-02-02', 'ru')"
        )
        self.session.connection().exec_driver_sql("UPDATE patch_notes SET update_id=20 WHERE id=2")

    def load(self):
        return asyncio.run(get_home_stories(self.adapter))

    def test_strict_fallback_and_live_visibility(self):
        self.prepare()
        result = self.load()
        self.assertEqual(result['latest'].id, 20)
        self.assertEqual(result['source'].id, 10)
        self.assertEqual(len(result['stories']), 1)
        # Forum-hidden author is eligible; site-hidden higher score is excluded.
        self.assertEqual(result['stories'][0].username, 'Player7')
        self.assertEqual(result['stories'][0].patchnote, 'patch')
        self.session.connection().exec_driver_sql('UPDATE users SET site_hidden=1 WHERE id=7')
        self.assertEqual(self.load()['stories'][0].username, 'Player1')
        self.session.connection().exec_driver_sql('UPDATE users SET site_hidden=1 WHERE id=1')
        self.assertEqual(self.load()['stories'], [])
        self.assertEqual(self.load()['latest'].id, 20)

    def test_two_distinct_patchnotes_maximum_and_latest(self):
        self.prepare()
        self.session.connection().exec_driver_sql('UPDATE patch_notes SET update_id=10 WHERE id=2')
        self.session.connection().exec_driver_sql("INSERT INTO patch_notes VALUES (3, 10, 3, 'text', '3', 'third', 'third')")
        self.session.connection().exec_driver_sql("INSERT INTO suggestion_patchnote VALUES (20, 1, 2, 'done', 'вровень'), (21, 1, 3, 'done', 'вровень')")
        self.session.connection().exec_driver_sql('INSERT INTO suggestion_candidate VALUES (20, 1, 2, 4), (21, 1, 3, 3)')
        result = self.load()
        self.assertEqual(result['latest'].id, result['source'].id)
        self.assertEqual(len(result['stories']), 2)
        self.assertEqual(len({s.patchnote_id for s in result['stories']}), 2)

    def test_no_updates(self):
        self.prepare()
        self.session.connection().exec_driver_sql('DELETE FROM patch_notes')
        self.assertEqual(self.load(), {'latest': None, 'source': None, 'stories': []})

