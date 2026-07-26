import time
from helpers.logger import internal_logger as logger
from helpers.dates import parse_forum_ts
from main import get, minimal_timesleep
from database.uow import UnitOfWork
from database.db_functions.db_user import get_all_users, update_user_dates

# сколько юзеров пишем одной транзакцией (одна UoW на чанк, а не на юзера)
CHUNK = 50


def enrich_users():
    """Проходит всех юзеров из базы, тянет их профиль /u/{username}.json и
    проставляет created_at + last_seen_at (timezone-aware). Идемпотентно —
    можно гонять повторно, просто перезапишет даты.
    """
    logger.info("Started enriching users with dates")

    # 1) забираем всех юзеров из базы (короткая транзакция, сразу закрываем)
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

                created_at = parse_forum_ts(user.get('created_at'))
                last_seen_at = parse_forum_ts(user.get('last_seen_at'))
                # скрытый профиль отдаёт урезанный пейлоад: profile_hidden=True и
                # пустые даты. Ключа нет у обычных юзеров → False. Тем же UPDATE.
                hidden = bool(user.get('profile_hidden', False))
                update_user_dates(uow.session, user_id, created_at=created_at,
                                  last_seen_at=last_seen_at, hidden=hidden)
                logger.info(f"{username}: created={created_at} last_seen={last_seen_at} hidden={hidden}")

        logger.success(f"Committed users {start}..{start + len(chunk)} / {total}")


enrich_users()
