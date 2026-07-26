"""Проставляет ВНУТРЕННИЕ id, которые краул оставляет NULL.

Краул пишет только ФОРУМНЫЕ id (topics/posts.author_user_id, posts.
reply_to_post_number). Внутренние (author_id, reply_to_id) резолвятся тут —
отдельным проходом, потому что ссылаемая строка (юзер/родительский пост) на
момент вставки могла ещё не существовать.

Гонять ПОСЛЕ краула тем/постов (и после того, как юзеры залиты). Идемпотентно:
каждый резолвер трогает только свои NULL → можно перезапускать, напр. когда
доехали юзеры/посты, которых не было в прошлый раз.
"""
from helpers.logger import internal_logger as logger
from database.uow import UnitOfWork
from database.db_functions.db_topic import resolve_topic_authors
from database.db_functions.db_post import resolve_post_authors, resolve_post_replies


def resolve_all():
    logger.info("Резолв внутренних id (author_id / reply_to_id)...")
    with UnitOfWork() as uow:
        n_ta = resolve_topic_authors(uow.session)
        n_pa = resolve_post_authors(uow.session)
        n_pr = resolve_post_replies(uow.session)
    logger.success(
        f"Готово: topic.author_id={n_ta}, post.author_id={n_pa}, post.reply_to_id={n_pr}"
    )


if __name__ == "__main__":
    resolve_all()
