import asyncio
from datetime import datetime
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from sqlalchemy import create_engine
from sqlalchemy.orm import Session
from db.queries import search_patchnotes_page
from schemas import PatchnoteSearchItem
from test_news_filters import AsyncSessionAdapter


class PatchnoteSearchTests(unittest.TestCase):
    def setUp(self):
        self.engine = create_engine("sqlite://")
        with self.engine.begin() as conn:
            raw = conn.connection.driver_connection
            raw.create_collation("und-x-icu", lambda a, b: (a > b) - (a < b))
            raw.create_function("lower", 1, lambda value: value.lower())
            conn.exec_driver_sql("CREATE TABLE updates (id INTEGER PRIMARY KEY, news_id INTEGER, lang TEXT, title TEXT, published_at DATETIME)")
            conn.exec_driver_sql("CREATE TABLE patch_notes (id INTEGER PRIMARY KEY, update_id INTEGER, num INTEGER, patchnote TEXT, type TEXT)")
            conn.exec_driver_sql("INSERT INTO updates VALUES (1, 101, 'ru', 'Old', '2025-01-01'), (2, 202, 'ru', 'MP 40 title only', '2026-01-01'), (3, 303, 'en', 'English', '2026-02-01')")
            for row in [
                (1, 1, 1, 'Исправлена отдача MP 40', 'bugfix'),
                (2, 2, 2, 'Изменена отдача MP 40', 'balance'),
                (3, 2, 1, 'Добавлен MP 40', 'feature'),
                (4, 2, 3, 'Другое оружие', 'bugfix'),
                (5, 3, 1, 'MP 40 fix', 'bugfix'),
                (6, 1, 2, 'Точность 10%_test', 'bugfix'),
            ]:
                conn.exec_driver_sql('INSERT INTO patch_notes VALUES (?, ?, ?, ?, ?)', row)
        self.session = Session(self.engine)
        self.adapter = AsyncSessionAdapter(self.session)

    def tearDown(self):
        self.session.close()
        self.engine.dispose()

    def search(self, query='', kind=None, offset=0, limit=20, lang='ru'):
        return asyncio.run(search_patchnotes_page(self.adapter, query, kind, offset, limit, lang))

    def test_text_type_language_and_response(self):
        rows, total = self.search('  mp 40  ')
        self.assertEqual(total, 3)
        self.assertEqual([row.patchnote_id for row in rows], [3, 2, 1])
        self.assertIsInstance(PatchnoteSearchItem.model_validate(rows[0]).published_at, datetime)
        rows, total = self.search('MP 40', 'bugfix')
        self.assertEqual((total, [row.news_id for row in rows]), (1, [101]))
        self.assertEqual(self.search('mp 40', lang='en')[1], 1)
        self.assertEqual(self.search('ИСПРАВЛЕНА')[1], 1)

    def test_paging_empty_and_literal_wildcards(self):
        rows, total = self.search('MP 40', offset=1, limit=1)
        self.assertEqual((total, [row.patchnote_id for row in rows]), (3, [2]))
        self.assertEqual(self.search('nothing'), ([], 0))
        self.assertEqual(self.search('%_')[1], 1)
        self.assertEqual(self.search(kind='balance')[1], 1)
        self.assertEqual(self.search('MP40')[1], 0)


if __name__ == '__main__':
    unittest.main()
