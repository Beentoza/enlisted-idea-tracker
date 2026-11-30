import asyncio
import constants
import time
from helpers.logger import internal_logger as logger
from get_data.forum.dates import parse_forum_ts
from get_data.forum.api import FORUM_BASES, get, minimal_timesleep
from database.factory import create_session_factory
from database.uow import UnitOfWork
from database.db_functions.db_user import get_all_users, update_user_dates
import argparse

# users written per transaction (one UoW per chunk, not per user)
CHUNK = 50

def get_user_data(user):
    created_at = parse_forum_ts(user.get('created_at'))
    last_seen_at = parse_forum_ts(user.get('last_seen_at'))
    hidden = bool(user.get('profile_hidden', False))
    return created_at, last_seen_at, hidden

def monthly_visitors(forum="ru"):
    page = 0
    while True:
        time.sleep(minimal_timesleep)
        items = get(f'/directory_items.json?period=monthly&order=days_visited&page={page}', forum=forum)['directory_items']
        if not items:
            return
        for item in items:
            if item['days_visited'] == 0:
                return
            yield item['user']['id'], item['user']['username']
        page += 1

async def enrich_users(full=False, forum="ru"):
    """Fetches the /u/{username}.json profile of users from the database and
    sets created_at, last_seen_at (timezone-aware) and hidden.

    With --all every stored user is refreshed; otherwise only stored users who
    visited the forum in the last month. Idempotent: the dates are combined with the
    stored ones and the user's posts (earliest created_at, latest last_seen_at).
    """
    engine, session_local = create_session_factory(
        constants.SYNC_POOL_SIZE, constants.SYNC_MAX_OVERFLOW, constants.SYNC_POOL_TIMEOUT,
    )
    try:
        logger.info("Started enriching users with dates")
        total = 0
        if full:
            # short transaction, closed before the network calls
            async with UnitOfWork(session_local) as uow:
                rows = await get_all_users(uow.session, forum=forum)   # [(user_id, username), ...]
            total = len(rows)
            logger.info(f"Users to enrich: {total}")

            for start in range(0, total, CHUNK):
                chunk = rows[start:start + CHUNK]
                async with UnitOfWork(session_local) as uow:
                    for user_id, username in chunk:
                        time.sleep(minimal_timesleep)
                        try:
                            user = get(f'/u/{username}.json', forum=forum)['user']
                        except Exception as e:
                            logger.error(f"{username}: {e}")
                            continue
                        created_at, last_seen_at, hidden = get_user_data(user)
                        await update_user_dates(uow.session, user_id, created_at=created_at,
                                          last_seen_at=last_seen_at, hidden=hidden, forum=forum)
                        logger.info(f"{username}: created={created_at} last_seen={last_seen_at} hidden={hidden}")

        else:
                async with UnitOfWork(session_local) as uow:
                    known = {user_id for user_id, _ in await get_all_users(uow.session, forum=forum)}
                for user_id, username in monthly_visitors(forum=forum):
                    if user_id not in known:
                        continue
                    time.sleep(minimal_timesleep)
                    total += 1
                    try:
                        user = get(f'/u/{username}.json', forum=forum)['user']
                    except Exception as e:
                        logger.error(f"{username}: {e}")
                        continue
                    created_at, last_seen_at, hidden = get_user_data(user)
                    async with UnitOfWork(session_local) as uow:
                        await update_user_dates(uow.session, user_id, created_at=created_at,
                                          last_seen_at=last_seen_at, hidden=hidden, forum=forum)

        logger.success(f"Committed users {total}")
    finally:
        await engine.dispose()


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--forum", choices=FORUM_BASES, default="ru")
    parser.add_argument("--all", action="store_true")
    args = parser.parse_args()
    asyncio.run(enrich_users(full=args.all, forum=args.forum))
