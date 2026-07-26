"""Отбирает юзеров, которым делаем Wrapped-профиль (users.wrapped_eligible).

Критерий за всё время: >=300 постов ИЛИ >=50 созданных тем (пороги — константы
в db_user). Проставляет True/False ВСЕМ юзерам одним UPDATE плюс дату вердикта.

Гонять ПОСЛЕ resolve.py: счёт идёт по внутреннему posts.author_id, который
проставляет резолв. На нерезолвленной базе проход отработает без ошибки и
запишет «False всем» — тихо и неправильно.

Перезапускаемый, но не накопительный: каждый прогон перезаписывает снимок
целиком. Это осознанно — список кандидатов должен быть согласован с одной датой,
под него идёт LLM-прогон Wrapped.

Запуск:  .\.venv\Scripts\python.exe mark_wrapped.py
"""
from helpers.logger import internal_logger as logger
from database.uow import UnitOfWork
from database.db_functions.db_user import mark_wrapped_eligible, wrapped_breakdown


def mark_wrapped():
    logger.info("Отбор кандидатов на Wrapped-профиль...")
    with UnitOfWork() as uow:
        mark_wrapped_eligible(uow.session)
        total, by_posts, only_topics = wrapped_breakdown(uow.session)
    logger.success(
        f"Готово: кандидатов {total} (по постам {by_posts}, только по темам {only_topics})"
    )


if __name__ == "__main__":
    mark_wrapped()
