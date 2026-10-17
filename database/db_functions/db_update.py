"""Слой БД таблицы updates: запись краула и ОДНО правило отбора в корпус правок.

Правило отбора живёт здесь целиком и в одном экземпляре. Соблазн был написать
его дважды — SQL для выборки и питоновский двойник для отчёта, — и это ровно
тот случай, когда две копии разъезжаются молча: отчёт продолжает показывать
старую цифру. Поэтому select_architect_updates отдаёт вместе со строкой ещё и
ПРИЧИНУ (by_tag / by_title) и kind, а считает их та же самая SQL.
"""
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert

from database.models.Updates import Update
from helpers.logger import internal_logger as logger


def add_update(session, news_id, title, text, published_at, site_tag=None, images=None):
    """Кладёт/обновляет новость в ПЕРЕДАННУЮ сессию через PG UPSERT.
    Только execute — commit/rollback за UnitOfWork (тот же контракт, что add_topic).

    ON CONFLICT (news_id) DO UPDATE делает перезапуск краула идемпотентным:
    прогон, оборванный на 500-й новости, догоняет остальные и заодно освежает
    уже записанные, а не падает на первичном ключе.

    Обязательные аргументы — не небрежность, а зеркало NOT NULL: у add_topic
    все поля со значением по умолчанию потому, что в topics они nullable, а
    здесь новость без заголовка, текста или даты в таблицу не кладётся вовсе —
    её отбраковывает парсер, и добраться сюда с None она не должна.

    site_tag НЕ пропускается через set_ по-особому: он тоже зеркало сайта, и
    если редактор снял тег, перекраул обязан снять его и у нас.
    """
    values = dict(title=title, text=text, site_tag=site_tag,
                  images=list(images or []), published_at=published_at)
    stmt = insert(Update).values(news_id=news_id, **values).on_conflict_do_update(
        index_elements=["news_id"],   # PK новости
        set_=values,
    )
    session.execute(stmt)
    logger.debug(f"Upserted news {news_id}: {title}")


def get_stored_news_ids(session):
    """id новостей, которые уже лежат в базе — для инкрементального прогона.

    Возвращает set: краул сверяет по нему список ДО того, как открыть статью,
    поэтому экономятся не строки в базе, а запросы к чужому сайту.
    """
    return {row[0] for row in session.execute(select(Update.news_id)).all()}
