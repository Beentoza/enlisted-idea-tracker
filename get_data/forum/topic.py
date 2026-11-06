import asyncio
import constants
import argparse
from itertools import count
import time
from helpers.logger import internal_logger as logger
from get_data.forum.dates import parse_forum_ts
from get_data.forum.post_parse import clean_cooked, extract_like_count
from database.factory import create_session_factory
from database.uow import UnitOfWork
from database.db_functions.db_topic import add_topic, get_last_posted
from database.db_functions.db_post import add_post, count_topic_posts
from database.db_functions.db_user import add_users_bulk
from database.models.Topics import TopicStatus
from get_data.forum.api import FORUM_BASES, get, minimal_timesleep


TOPICS_PAGE_LIST = 30
async def collect_changed(full=False, forum="ru", *, session_local):
    FORUM_BASES[forum]
    changed, seen, unchanged = [], set(), 0
    for topic_page in count():
        time.sleep(minimal_timesleep)
        topics = read_topic_page(topic_page, forum=forum)['topic_list']['topics']
        if not topics:
            break

        async with UnitOfWork(session_local) as uow:
            known = await get_last_posted(uow.session, [t['id'] for t in topics], forum=forum)

        for t in topics:
            if t['id'] in seen:
                continue
            seen.add(t['id'])
            last_posted = parse_forum_ts(t.get('last_posted_at'))
            stored = known.get(t['id'])
            if stored is None or (last_posted and last_posted > stored):
                changed.append((t['slug'], t['id']))
                unchanged = 0
            elif not t.get('pinned'):
                unchanged += 1

        logger.success(f"Read topic page {topic_page}, changed so far: {len(changed)}")
        if not full and unchanged >= TOPICS_PAGE_LIST:
            break
    return changed


async def topic_searching(full=False, forum="ru"):
    engine, session_local = create_session_factory(
        constants.SYNC_POOL_SIZE, constants.SYNC_MAX_OVERFLOW, constants.SYNC_POOL_TIMEOUT,
    )
    try:
        changed = await collect_changed(full, forum=forum, session_local=session_local)
        failed = []
        logger.info(f"[{forum}] {len(changed)} topics to read, oldest first")
        for topic_slug, topic_id in reversed(changed):
            try:
                async with UnitOfWork(session_local) as uow:
                    authors = {}   # distinct topic authors, upserted in one batch before commit
                    known_posts = await count_topic_posts(uow.session, topic_id, forum=forum)
                    cycles = await read_topic_head(uow.session, topic_slug, topic_id, authors, forum=forum)

                    for topic_messages_page in range(max(2, known_posts // 20), cycles+1):
                        logger.debug(f"Intopic page {topic_messages_page}")
                        time.sleep(minimal_timesleep)
                        await read_topic_messages(uow.session, topic_slug, topic_id, topic_messages_page, authors, forum=forum)

                    await add_users_bulk(uow.session, authors, forum=forum)
            except Exception as e:
                failed.append(topic_id)
                logger.error(f"[{forum}] Topic {topic_id} failed, skipping: {e}")
                continue
        logger.info(f"[{forum}] Topics saved: {len(changed) - len(failed)}, failed: {len(failed)}")
        return failed
    finally:
        await engine.dispose()

def read_topic_page(topic_page, forum="ru"):
    result = get(f'/latest.json?page={topic_page}', forum=forum)
    return  result


def _collect_author(p, authors):
    """Adds the post's author to the {user_id: {fields}} accumulator.
    topic_searching upserts it into users in one batch at the end of the UoW
    (add_users_bulk) instead of one execute per author. The group and
    pixelstorm_id exist only in the post payload. A repeated author just
    overwrites the entry (same values). The key set matches add_users_bulk.
    """
    uid = p.get('user_id')
    if uid is None:
        return
    custom = p.get('user_custom_fields') or {}
    pixel = custom.get('PixelStorm_id')
    authors[uid] = {
        "username": p.get('username'),
        "avatar_template": p.get('avatar_template'),
        "primary_group_name": p.get('primary_group_name'),
        "pixelstorm_id": str(pixel) if pixel is not None else None,
    }


async def save_posts(session, posts, authors, forum="ru"):
    """Writes post_stream['posts'] through add_post and collects their authors
    into the `authors` accumulator (batch upsert into users at the end of the
    UoW). Service posts (post_type != 1) are skipped.
    """
    for p in posts:
        if p.get('post_type') != 1:
            continue
        _collect_author(p, authors)
        text_clean = clean_cooked(p.get('cooked'))
        await add_post(
            session,
            forum=forum,
            forum_post_id=p['id'],
            topic_id=p['topic_id'],
            post_number=p.get('post_number'),
            author_user_id=p.get('user_id'),
            reply_to_post_number=p.get('reply_to_post_number'),
            cooked=p.get('cooked'),
            text_clean=text_clean,
            created_at=parse_forum_ts(p.get('created_at')),
            like_count=extract_like_count(p.get('actions_summary')),
            reads=p.get('reads'),
            version=p.get('version'),
        )

async def read_topic_head(session, topic_slug, topic_id, authors, forum="ru"):
    topic = get(f'/t/{topic_slug}/{topic_id}.json', forum=forum)
    creator = topic.get('details', {}).get('created_by') or {}
    if creator.get('id') is not None:
        _collect_author({**creator, 'user_id': creator['id']}, authors)
    logger.info(f"Reading topic id {topic_id}: {topic_slug}, posts {topic['posts_count']}, created at {topic['created_at'][:10]}, last posted at {topic['last_posted_at'][:10]}")
    logger.debug('Intopic page 1')

    # The forum author_user_id (topic['user_id']) comes with the payload, so store it right away.
    await add_topic(
        session,
        forum=forum,
        topic_id=topic['id'],
        author_user_id=topic.get('user_id', creator.get('id')),
        title=topic.get('title'),
        slug=topic.get('slug'),
        category_id=topic.get('category_id'),
        tags=topic.get('tags'),
        created_at=parse_forum_ts(topic.get('created_at')),
        last_posted_at=parse_forum_ts(topic.get('last_posted_at')),
        posts_count=topic.get('posts_count'),
        reply_count=topic.get('reply_count'),
        highest_post_number=topic.get('highest_post_number'),
        like_count=topic.get('like_count'),
        views=topic.get('views'),
        participant_count=topic.get('participant_count'),
        word_count=topic.get('word_count'),
        status=TopicStatus.from_flags(topic.get('closed'), topic.get('archived')),
        pinned_at=parse_forum_ts(topic.get('pinned_at')),
    )

    # page 1 posts come in the same payload (post_stream['posts']); save them in the same session
    await save_posts(session, topic['post_stream'].get('posts', []), authors, forum=forum)

    # stream holds the ids of all posts in the topic; 20 posts per page gives the page count
    messages_len = len(topic['post_stream']['stream'])
    cycles = (messages_len+19) // 20
    return cycles



async def read_topic_messages(session, topic_slug: str, topic_id: int, page: int, authors, forum="ru"):
    """Reads one page of the topic's posts and saves them."""
    data = get(f"/t/{topic_slug}/{topic_id}.json?page={page}", forum=forum)
    await save_posts(session, data['post_stream'].get('posts', []), authors, forum=forum)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--forum", choices=FORUM_BASES, default="ru")
    parser.add_argument("--full", action="store_true")
    args = parser.parse_args()
    raise SystemExit(1 if asyncio.run(topic_searching(full=args.full, forum=args.forum)) else 0)
