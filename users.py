import sys

import requests
import time
from helpers.logger import internal_logger as logger
from main import get, minimal_timesleep
from database.uow import UnitOfWork
from database.db_functions.db_user import add_user

USERS_PAGE_LIST = 50
path = get(f'/about.json')

user_count = path['about']['stats']['user_count']
user_cycles = (user_count + USERS_PAGE_LIST - 1) // USERS_PAGE_LIST

global users_found
def user_searching():


    logger.info('Started work')
    for user_page in range(0, user_cycles + 1):
        logger.info(f"Reading users page {user_page}")
        time.sleep(minimal_timesleep)
        user_list = read_users_page(user_page)
        if user_page >= 500:
            logger.success(f"Stopping")

        users = user_list['directory_items']

        # страница пустая → директория кончилась раньше расчётного user_count
        if not users:
            logger.error(f"No more users on page {user_page}, stopping")
            break

        # одна UoW на страницу: все юзеры страницы уходят одной транзакцией/сессией
        # with UnitOfWork() as uow:
        for item in users:
            res = read_user("uow.session", item)
            if not res:
                sys.exit()


def read_users_page(user_page):
    return get(f'/directory_items.json?period=all&order=likes_received&page={user_page}')

def read_user(session, item):
    try:
        user = item['user']
        logger.info(f"Reading user id {user['id']}: {user['username']}")
        if user['username'] == '_TheLucky_' or user['username'] == '_TheLucky' or user['username'] == 'TheLucky':
            logger.success('found')
        if item['likes_received'] < 30:
            logger.success(f"No more users")
            return False

        # add_user(
        #     session,
        #     user_id=user['id'],
        #     username=user['username'],
        #     avatar_template=user['avatar_template'],
        #     account=False,
        #
        # )
        logger.info(f"Found user {user['username']}")
        return True

    except Exception as e:
        logger.error(e)
        raise


user_searching()
