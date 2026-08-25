
from datetime import datetime, timezone, timedelta

from sqlalchemy import select, update, delete

import constants
from database.models.CutTopics import CutTopic
from database.models.PatchNotes import PatchNote
from database.models.Updates import Update
from helpers.logger import internal_logger as logger



_FREE = (
    CutTopic.model.is_(None),
    CutTopic.status.is_not(True),
    CutTopic.retries < constants.MAX_CUT_RETRIES,
)

_COLS = (
    CutTopic.topic_id,
    CutTopic.tokens_input,
    CutTopic.tokens_output,
)




def get_update(session):
    logger.debug("Called function")
    stmt = (select(*_COLS)
            .where(*_FREE)
            .order_by(CutTopic.topic_id)
            .limit(1)
            .with_for_update(skip_locked=True))
    return session.execute(stmt).first()


def update_topic(session, topic_id, model):
    """Застолбить тему: проставить model и время запроса.

    created_at — не «когда создана строка», а «когда тема ушла в модель». По
    нему сметатель считает, что тема зависла, поэтому ставить его обязан тот же
    UPDATE, что проставляет model, — иначе между ними есть окно, в котором тема
    застолблена и невидима сметателю.
    """
    logger.debug("Called function")
    result = session.execute(
        update(CutTopic)
        .where(CutTopic.topic_id == topic_id)
        .values(model=model, created_at=datetime.now(timezone.utc))
    )
    return result.rowcount


def cut_success(session, topic_id, ideas, dropped=0):
    """Тема разобрана: записать идеи и закрыть её — status=True.

    ideas — последовательность пар (suggestion, anchor) В ПОРЯДКЕ ОТВЕТА
    модели. num проставляется здесь, 1..N, чтобы нумерация была одна на весь
    проход, а не у каждого вызывающего своя.

    ПУСТОЙ СПИСОК — ЗАКОННЫЙ ИСХОД, А НЕ ПРОВАЛ. Ответ «НЕТ ИДЕЙ» значит, что
    тема разобрана и просьб в ней нет: строк ноль, status=True. Отличить её от
    неразобранной можно только по cut_topics — ради этого состояние там и лежит.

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
        update(CutTopic)
        .where(CutTopic.topic_id == topic_id)
        .values(status=True, fail_reason=None, dropped_ideas=dropped)
    )
    return len(rows)


def cut_failed(session, topic_id, reason):
    """Тема забракована: снять застолбление и нарастить счётчик попыток.

    model и created_at обнуляются, поэтому тема сразу возвращается в пул и её
    подберёт тот же раннер — отдельный проход перевывода не нужен. Упирается
    она в constants.MAX_CUT_RETRIES внутри _FREE.

    Строки suggestions тут не трогаются намеренно. Провал бывает частичным
    (модель вернула часть идей и оборвалась), и стирать уже записанное решает
    вызывающий, а не сеттер статуса.

    Возвращает rowcount: 0 значит, что темы с таким id нет.
    """
    logger.debug("Called function")
    result = session.execute(
        update(CutTopic)
        .where(CutTopic.topic_id == topic_id)
        .values(status=False, model=None, created_at=None,
                retries=CutTopic.retries + 1, fail_reason=reason)
    )
    return result.rowcount


def release_topic(session, topic_id):
    """Вернуть тему в пул: снять застолбление, статус не выставлять.

    retries сознательно НЕ трогается: освобождение — не отмена попытки.
    Сметатель возвращает тему в пул после зависшего запроса, и если бы он
    заодно обнулял счётчик, тема с битым текстом крутилась бы вечно.

    Идеи не удаляются: зависший запрос ничего не записал, а если тема
    возвращается после частичной записи — старые строки снимет DELETE
    в cut_success при следующем удачном проходе.
    """
    logger.debug("Called function")
    result = session.execute(
        update(CutTopic)
        .where(CutTopic.topic_id == topic_id)
        .values(model=None, status=None, created_at=None)
    )
    return result.rowcount
