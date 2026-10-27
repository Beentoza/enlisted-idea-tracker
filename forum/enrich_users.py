import time
from helpers.logger import internal_logger as logger
from forum.dates import parse_forum_ts
from forum.api import get, minimal_timesleep
from database.uow import UnitOfWork
from database.db_functions.db_user import get_all_users, update_user_dates
import argparse

parser = argparse.ArgumentParser()
parser.add_argument("--all", action="store_true")   # есть флаг → True, нет → False
args = parser.parse_args()
# сколько юзеров пишем одной транзакцией (одна UoW на чанк, а не на юзера)
CHUNK = 50

def get_user_data(user):
    created_at = parse_forum_ts(user.get('created_at'))
    last_seen_at = parse_forum_ts(user.get('last_seen_at'))
    hidden = bool(user.get('profile_hidden', False))
    return created_at, last_seen_at, hidden

def monthly_visitors():
    page = 0
    while True:
        time.sleep(minimal_timesleep)
        items = get(f'/directory_items.json?period=monthly&order=days_visited&page={page}')['directory_items']
        if not items:
            return
        for item in items:
            if item['days_visited'] == 0:
                return
            yield item['user']['id'], item['user']['username']
        page += 1

def enrich_users():
    """Проходит всех юзеров из базы, тянет их профиль /u/{username}.json и
    проставляет created_at + last_seen_at (timezone-aware). Идемпотентно —
    можно гонять повторно, просто перезапишет даты.
    """
    logger.info("Started enriching users with dates")
    total = 0
    # 1) забираем всех юзеров из базы (короткая транзакция, сразу закрываем)
    if args.all:
        with UnitOfWork() as uow:
            rows = get_all_users(uow.session)   # [(user_id, username), ...]
        total = len(rows)
        logger.info(f"Users to enrich: {total}")

        # 2) обрабатываем чанками — одна UoW (сессия/транзакция) на чанк
        for start in range(0, total, CHUNK):
            chunk = rows[start:start + CHUNK]
            with UnitOfWork() as uow:
                for user_id, username in chunk:
                    time.sleep(minimal_timesleep)
                    try:
                        user = get(f'/u/{username}.json')['user']
                    except Exception as e:
                        logger.error(f"{username}: {e}")
                        continue
                    created_at, last_seen_at, hidden = get_user_data(user)
                    update_user_dates(uow.session, user_id, created_at=created_at,
                                      last_seen_at=last_seen_at, hidden=hidden)
                    logger.info(f"{username}: created={created_at} last_seen={last_seen_at} hidden={hidden}")

    else:
            with UnitOfWork() as uow:
                known = {user_id for user_id, _ in get_all_users(uow.session)}
            for user_id, username in monthly_visitors():
                if user_id not in known:
                    continue
                time.sleep(minimal_timesleep)
                total += 1
                try:
                    user = get(f'/u/{username}.json')['user']
                except Exception as e:
                    logger.error(f"{username}: {e}")
                    continue
                created_at, last_seen_at, hidden = get_user_data(user)
                with UnitOfWork() as uow:
                    update_user_dates(uow.session, user_id, created_at=created_at,
                                      last_seen_at=last_seen_at, hidden=hidden)

    logger.success(f"Committed users {total}")


enrich_users()
