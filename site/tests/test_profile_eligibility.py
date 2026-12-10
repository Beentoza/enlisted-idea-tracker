"""Profile eligibility regressions; run with unittest discover -s site/tests."""
import asyncio
from pathlib import Path
import sys
import unittest

from sqlalchemy import and_, create_engine, select
from sqlalchemy.orm import Session

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from database.models import Suggestion, Topic, User
from db.queries import (
    HAS_SUGGESTIONS, get_user_by_username, get_users_page, search_users,
)


class AsyncSessionAdapter:
    def __init__(self, session):
        self.session = session

    async def execute(self, statement):
        return self.session.execute(statement)


class ProfileEligibilityTests(unittest.TestCase):
    def setUp(self):
        self.engine = create_engine("sqlite://")
        User.__table__.create(self.engine)
        with self.engine.begin() as conn:
            conn.exec_driver_sql(
                "CREATE TABLE topics (id INTEGER PRIMARY KEY, author_id INTEGER, forum TEXT)"
            )
            conn.exec_driver_sql(
                "CREATE TABLE suggestions (id INTEGER PRIMARY KEY, topic_id INTEGER)"
            )
            conn.exec_driver_sql(
                "CREATE TABLE suggestion_patchnote (id INTEGER PRIMARY KEY, suggestion_id INTEGER, relation TEXT)"
            )
            conn.exec_driver_sql(
                "INSERT INTO suggestion_patchnote VALUES (1, 1, 'done'), (2, 3, 'near'), (3, 4, 'done'), (4, 5, 'done'), (5, 6, 'done')"
            )
            conn.exec_driver_sql(
                "INSERT INTO topics VALUES "
                "(1, 1, 'ru'), (2, 2, 'ru'), (3, 3, 'en'), "
                "(4, 4, 'ru'), (5, 5, 'ru'), (6, 6, 'en'), (8, 8, 'ru')"
            )
            # Multiple ideas must not duplicate the author. A topic without ideas
            # and ideas on another forum must not grant access.
            conn.exec_driver_sql(
                "INSERT INTO suggestions VALUES (1, 1), (2, 1), (3, 3), "
                "(4, 4), (5, 5), (6, 6), (7, 8)"
            )
        self.session = Session(self.engine)
        self.session.add_all([
            User(id=1, user_id=1, forum="ru", username="NewAuthor", wrapped_eligible=False),
            User(id=2, user_id=2, forum="ru", username="OldWrapped", wrapped_eligible=True),
            User(id=3, user_id=3, forum="ru", username="EnglishTopic"),
            User(id=4, user_id=4, forum="ru", username="ForumHidden", hidden=True),
            User(id=5, user_id=5, forum="ru", username="SiteHidden", site_hidden=True),
            User(id=6, user_id=6, forum="en", username="EnglishUser"),
            User(id=7, user_id=7, forum="ru", username="NoTopics", wrapped_eligible=True),
            User(id=8, user_id=8, forum="ru", username="UnmatchedIdeas"),
        ])
        # SQLite does not interpret the model's PostgreSQL string default
        # 'false' as a boolean; set public users explicitly in this fixture.
        for user in self.session.new:
            if user.site_hidden is None:
                user.site_hidden = False
        self.session.commit()
        self.async_session = AsyncSessionAdapter(self.session)

    def tearDown(self):
        self.session.close()
        self.engine.dispose()

    def test_search_admits_idea_authors_regardless_of_forum_privacy(self):
        self.assertEqual(asyncio.run(search_users(self.async_session, "")), ["ForumHidden", "NewAuthor"])

    def test_profile_uses_ideas_instead_of_wrapped_status(self):
        user = asyncio.run(get_user_by_username(self.async_session, "newauthor"))
        self.assertEqual(user.id, 1)
        forum_hidden_user = asyncio.run(get_user_by_username(self.async_session, "forumhidden"))
        self.assertEqual(forum_hidden_user.id, 4)
        for nickname in ("OldWrapped", "EnglishTopic", "SiteHidden",
                         "EnglishUser", "NoTopics", "UnmatchedIdeas"):
            with self.subTest(nickname=nickname):
                self.assertIsNone(asyncio.run(
                    get_user_by_username(self.async_session, nickname)
                ))

    def test_same_nickname_and_external_id_resolve_separately_by_forum(self):
        english_user = self.session.get(User, 6)
        english_user.username = "newauthor"
        english_user.user_id = 1
        self.session.commit()

        self.assertEqual(asyncio.run(search_users(self.async_session, "AUTHOR", forum="ru")), ["NewAuthor"])
        self.assertEqual(asyncio.run(search_users(self.async_session, "AUTHOR", forum="en")), ["newauthor"])
        self.assertEqual(asyncio.run(
            get_user_by_username(self.async_session, "NEWAUTHOR", forum="ru")
        ).id, 1)
        self.assertEqual(asyncio.run(
            get_user_by_username(self.async_session, "NEWAUTHOR", forum="en")
        ).id, 6)

    def test_admin_can_still_manage_hidden_idea_authors(self):
        users, total = asyncio.run(get_users_page(self.async_session, 0, 20))
        self.assertEqual(total, 3)
        self.assertEqual({user.id for user in users}, {1, 4, 5})

    def test_profile_links_work_with_outer_topic_and_suggestion_joins(self):
        # These tables also occur inside HAS_SUGGESTIONS. They must remain in
        # its subquery rather than being accidentally correlated to this join.
        stmt = (
            select(User.username, and_(User.forum == "ru", HAS_SUGGESTIONS))
            .select_from(User)
            .join(Topic, Topic.author_id == User.id)
            .join(Suggestion, Suggestion.topic_id == Topic.id)
        )
        rows = self.session.execute(stmt).all()
        self.assertTrue(all(has_profile for name, has_profile in rows if name == "NewAuthor"))
        self.assertFalse(any(has_profile for name, has_profile in rows
                             if name in ("EnglishTopic", "EnglishUser")))


if __name__ == "__main__":
    unittest.main()
