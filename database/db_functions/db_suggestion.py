"""Слой БД для нарезки тем на предложения (шаг 6 «архитектора»).

ЕДИНИЦА РАБОТЫ — ТЕМА, ЕДИНИЦА ХРАНЕНИЯ — ИДЕЯ
    Один запрос к модели = одна тема = от нуля до N строк suggestions. Поэтому
    состояние запроса живёт на теме (topics.cut_*), а не в suggestions: у
    провалившейся темы идей нет, записать её провал в таблицу идей некуда.

ГРАНИЦА ВЛАДЕНИЯ
    Этот модуль — единственный, кто пишет topics.cut_* и suggestions. Остальные
    колонки topics принадлежат краулу (db_topic.add_topic), и ни одна функция
    отсюда их не трогает.

ЗАСТОЛБЛЕНИЕ
    От двух раннеров на одной теме спасает не значение статуса, а захват:
    with_for_update(skip_locked=True) на отборе + UPDATE cut_model в той же
    транзакции (см. get_topic_for_cut). Второй процесс заблокированную строку
    пропустит, а когда лок снимется — у неё уже cut_model IS NOT NULL, и в
    отбор она не попадёт. Отдельного значения in_progress для этого не нужно.

КОММИТ — ЗА UnitOfWork
    Функции делают только execute (контракт database/uow.py:3). Захват и запись
    результата обязаны лежать внутри ОДНОЙ UoW каждый, иначе между SELECT и
    UPDATE появляется окно.
"""
from datetime import datetime, timezone, timedelta

from sqlalchemy import select, update, delete

import constants
from database.models.Topics import Topic
from database.models.Suggestions import Suggestion
from helpers.logger import internal_logger as logger


# Свободная тема: не застолблена, не переспрашивалась, не терминальна.
# Тот же набор, что _FREE у db_authorpart, — только по колонкам cut_*.
_FREE = (
    Topic.cut_model.is_(None),
    Topic.cut_status.is_(None),
    Topic.cut_retries == 0,
)


# --------------------------------------------------------------------------
# GETTER — отбор и застолбление
# --------------------------------------------------------------------------

def get_topic_for_cut(session, model):
    """Подобрать свободную тему раздела предложений и сразу застолбить её.

    Отбор и застолбление ОДНОЙ функцией, в отличие от db_authorpart, где они
    разведены (get_* + update_part). Там разведены не из принципа: селектор
    добирает в один запрос несколько частей и между добором считает остаток
    бюджета. Здесь одна тема = один запрос, добора нет, а слитая пара не
    оставляет окна между SELECT и UPDATE.

    ORDER BY topic_id, а не по размеру: у темы нет посчитанного бюджета
    (tokens_input у author_part взялся из нарезки, здесь его никто не считал),
    поэтому сортировать по «тяжести» нечем, а стабильный порядок делает прогон
    воспроизводимым.

    Возвращает (topic_id, title) или None, если свободных тем не осталось.
    ТЕЛО первого поста этот модуль не отдаёт: посты живут в posts, их собирает
    отдельный коллектор — по той же границе, по которой collect_posts отделён
    от select_parts.
    """
    logger.debug("Called function")
    row = session.execute(
        select(Topic.topic_id, Topic.title)
        .where(*_FREE, Topic.category_id.in_(constants.SUG_CATS))
        .order_by(Topic.topic_id)
        .limit(1)
        .with_for_update(skip_locked=True)
    ).first()

    if row is None:
        return None

    # cut_started_at ставит ТОТ ЖЕ UPDATE, что и cut_model: между ними иначе
    # есть окно, в котором тема застолблена, но невидима сметателю сирот.
    session.execute(
        update(Topic)
        .where(Topic.topic_id == row.topic_id)
        .values(cut_model=model, cut_started_at=datetime.now(timezone.utc))
    )
    return row


# --------------------------------------------------------------------------
# SETTERS — хорошая ячейка и плохая
# --------------------------------------------------------------------------

def cut_success(session, topic_id, ideas):
    """Хорошая ячейка: записать идеи темы и закрыть её — cut_status=True.

    ideas — последовательность пар (suggestion, anchor) В ПОРЯДКЕ ОТВЕТА
    модели. num проставляется здесь, 1..N, чтобы нумерация была одна на весь
    проход, а не у каждого вызывающего своя.

    ПУСТОЙ СПИСОК — ЗАКОННЫЙ ИСХОД, А НЕ ПРОВАЛ. Ответ «НЕТ ИДЕЙ» значит, что
    тема разобрана и просьб в ней нет: строк ноль, cut_status=True. Отличить её
    от неразобранной можно только по теме — ради этого состояние там и лежит.

    DELETE ПЕРЕД ВСТАВКОЙ — не перестраховка. При перевыводе темы (сметатель
    вернул её в пул, проход второй раз) старые строки остались бы на месте, и
    вставка легла бы на uq_suggestions_topic_num. Удаление и вставка в одной
    транзакции: пустого промежутка снаружи не видно.

    Возвращает число записанных идей.
    """
    logger.debug("Called function")
    session.execute(delete(Suggestion).where(Suggestion.topic_id == topic_id))

    rows = [
        {"topic_id": topic_id, "num": num, "suggestion": suggestion, "anchor": anchor}
        for num, (suggestion, anchor) in enumerate(ideas, start=1)
    ]
    if rows:
        session.execute(Suggestion.__table__.insert(), rows)

    session.execute(
        update(Topic)
        .where(Topic.topic_id == topic_id)
        .values(cut_status=True)
    )
    return len(rows)


def cut_failed(session, topic_id):
    """Плохая ячейка: запрос забракован, тема ждёт отдельного прохода.

    cut_retries растёт — по нему тему найдёт проход перевывода, и он же упрётся
    в constants.MAX_CUT_RETRIES. cut_model НЕ снимается: он и время запроса —
    улика, какой моделью и когда тема была испорчена.

    Строки suggestions тут не трогаются намеренно. Провал бывает частичным
    (модель вернула часть идей и оборвалась), и стирать уже записанное решает
    вызывающий, а не сеттер статуса.

    Возвращает rowcount: 0 значит, что темы с таким id нет.
    """
    logger.debug("Called function")
    result = session.execute(
        update(Topic)
        .where(Topic.topic_id == topic_id)
        .values(cut_status=False, cut_retries=Topic.cut_retries + 1)
    )
    return result.rowcount
