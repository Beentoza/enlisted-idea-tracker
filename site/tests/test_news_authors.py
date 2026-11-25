from datetime import datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from services.architect import pick_idea_authors


def author(number, **changes):
    values = dict(author_id=number, topic_pk=number, topic_id=number,
                  suggestion_num=1, topic_created_at=datetime(2020, 1, 1) + timedelta(days=number),
                  like_count=number, views=number)
    values.update(changes)
    return SimpleNamespace(**values)


class NewsAuthorsTests(unittest.TestCase):
    def test_full_order_has_no_duplicates_across_pages(self):
        rows = [author(i) for i in range(1, 34)]
        rows += [author(9, topic_pk=90, topic_id=90, like_count=100),
                 author(1, topic_pk=91, topic_id=91, like_count=500),
                 author(9, topic_pk=90, topic_id=90, suggestion_num=2, like_count=100)]
        full, total = pick_idea_authors(rows, popular_limit=None)
        initial, initial_total = pick_idea_authors(rows)
        self.assertEqual(total, 33)
        self.assertEqual(initial_total, total)
        self.assertEqual(initial, full[:5])
        pages = full[:5] + full[5:30] + full[30:55]
        self.assertEqual(len({row.author_id for row in pages}), total)
        self.assertEqual(pages[0].author_id, 1)
        self.assertEqual(pages[1].author_id, 9)
        self.assertEqual(pages[1].suggestion_num, 1)
        self.assertEqual(pages[1].topic_id, 90)
        self.assertEqual(full[total:], [])

    def test_empty_and_single_author(self):
        self.assertEqual(pick_idea_authors([], popular_limit=None), ([], 0))
        first = author(1)
        self.assertEqual(pick_idea_authors([first, first], popular_limit=None), ([first], 1))

    def test_tied_authors_keep_order_between_requests(self):
        rows = [author(i, like_count=0, views=0, topic_created_at=datetime(2020, 1, 1))
                for i in range(1, 10)]
        forward, _ = pick_idea_authors(rows, popular_limit=None)
        reverse, _ = pick_idea_authors(list(reversed(rows)), popular_limit=None)
        self.assertEqual(forward, reverse)


if __name__ == '__main__':
    unittest.main()
