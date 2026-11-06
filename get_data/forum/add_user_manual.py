"""Add a user by hand from a link to one of their posts (for deleted accounts).

The profile of a deleted Gaijin account returns 404, so its data cannot be
fetched from there; the post payload still carries the author fields.

Usage:
    python -m forum.add_user_manual "https://forum-ru.enlisted.net/t/slug/149923/45" [--dry]
"""
import asyncio
import constants
import re
import sys
from get_data.forum.api import get
from database.factory import create_session_factory
from database.uow import UnitOfWork
from database.db_functions.db_user import add_user
from helpers.logger import internal_logger as logger


def parse_url(url):
    """Extracts topic_id and post_number from /t/{slug}/{topic_id}/{post_number}."""
    m = re.search(r"/t/(?:[^/]+/)?(\d+)(?:/(\d+))?", url)
    if not m:
        raise SystemExit(f"Could not parse the link: {url}\nExpected .../t/slug/TOPIC/POST_NUMBER")
    topic_id = int(m.group(1))
    post_number = int(m.group(2)) if m.group(2) else 1
    return topic_id, post_number


def fetch_post(topic_id, post_number):
    page = (post_number - 1) // 20 + 1
    data = get(f"/t/{topic_id}.json?page={page}")
    for p in data["post_stream"].get("posts", []):
        if p.get("post_number") == post_number:
            return p
    # exact post number not found: fall back to the first post of the page
    posts = data["post_stream"].get("posts", [])
    return posts[0] if posts else None


async def main():
    engine, session_local = create_session_factory(
        constants.SYNC_POOL_SIZE, constants.SYNC_MAX_OVERFLOW, constants.SYNC_POOL_TIMEOUT,
    )
    try:
        args = sys.argv[1:]
        if not args:
            raise SystemExit('Pass a link to a post: python -m forum.add_user_manual "<url>"')

        url = args[0]
        dry = "--dry" in args

        topic_id, post_number = parse_url(url)
        logger.info(f"Topic {topic_id}, post_number {post_number}")

        p = fetch_post(topic_id, post_number)
        if not p:
            raise SystemExit("No post found at the link.")

        custom = p.get("user_custom_fields") or {}
        pixel = custom.get("PixelStorm_id")

        logger.info(f"Post author: user_id={p.get('user_id')} (the key posts are linked by), "
                    f"username={p.get('username')}, name={p.get('name')}, "
                    f"PixelStorm_id={pixel}, primary_group_name={p.get('primary_group_name')}")

        if p.get("user_id") is None:
            raise SystemExit("The post has no user_id (the author is fully anonymized), nothing to link posts by.")

        if dry:
            logger.info("--dry: nothing written.")
            return

        async with UnitOfWork(session_local) as uow:
            await add_user(
                uow.session,
                user_id=p.get("user_id"),
                username=p.get("username"),
                avatar_template=p.get("avatar_template"),
                primary_group_name=p.get("primary_group_name"),
                pixelstorm_id=str(pixel) if pixel is not None else None,
            )
        logger.success(f"Saved user_id={p.get('user_id')} ({p.get('username')}). "
                       "Posts are linked to it by author_user_id.")
    finally:
        await engine.dispose()


if __name__ == "__main__":
    asyncio.run(main())
