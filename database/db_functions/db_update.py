"""Слой БД таблицы updates: запись краула и ОДНО правило отбора в корпус правок.

Правило отбора живёт здесь целиком и в одном экземпляре. Соблазн был написать
его дважды — SQL для выборки и питоновский двойник для отчёта, — и это ровно
тот случай, когда две копии разъезжаются молча: отчёт продолжает показывать
старую цифру. Поэтому select_architect_updates отдаёт вместе со строкой ещё и
ПРИЧИНУ (by_tag / by_title) и kind, а считает их та же самая SQL.
"""
from sqlalchemy import select, and_, or_, case, func, false
from sqlalchemy.dialects.postgresql import insert

import constants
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


def _by_tag():
    """Тег сайта из наших списков. coalesce нужен из-за NULL: у 129 новостей
    тега нет, и без обёртки колонка-признак приезжала бы None вместо False
    (в WHERE это неважно, в отчёте — важно).
    """
    tags = tuple(constants.NEWS_PATCH_TAGS) + tuple(constants.NEWS_DRAFT_TAGS)
    return func.coalesce(Update.site_tag.in_(tags), false())


def _by_title():
    """Заголовок — ВТОРАЯ, независимая улика, и без неё отбор дырявый:
    тег ставился руками (у news_id 209 патчнот лежит под «Объявлением»), а
    129 новостей 2016-2024 не имеют тега вовсе.

    Шаблоны те же, что у форумного корпуса, и передаются ПАРАМЕТРАМИ, а не
    склейкой в текст запроса: кириллица в SQL-литерале дома ловит
    invalid byte sequence for encoding "UTF8".
    """
    return or_(
        and_(Update.title.like(constants.NEWS_TITLE_UPDATE),
             Update.title.op("~")(constants.NEWS_TITLE_VERSION_RE)),
        Update.title.like(constants.NEWS_TITLE_DEL),
    )


def _kind():
    """patch или draft — то же различение, что у форумного корпуса (кат. 55).

    Черновик решает не тег «важности», а вопрос ДАТЫ: у объявленной, но ещё не
    вышедшей правки дата новости — это не дата внедрения, и считать «за сколько
    месяцев до» от неё нельзя. Заголовочное правило даёт patch: под него
    попадают только новости с версией в заголовке, то есть вышедшие.
    """
    return case((Update.site_tag.in_(tuple(constants.NEWS_DRAFT_TAGS)), "draft"),
                else_="patch")


def select_architect_updates(session):
    """Новости, идущие в корпус правок: ТЕГ ИЛИ ЗАГОЛОВОК.

    Только select, транзакцией владеет UnitOfWork. Возвращает строки
    (news_id, published_at, title, site_tag, text, kind, by_tag, by_title):
    последние три — не данные таблицы, а решение отбора, посчитанное на лету.
    В updates оно не хранится СОЗНАТЕЛЬНО — перекраул затирал бы его молча,
    а правило пока меняется чаще, чем сами новости.

    Порядок по дате: корпус читается хронологически, и на равных датах нужен
    второй ключ, иначе два прогона дают разный порядок строк.
    """
    stmt = (
        select(Update.news_id, Update.published_at, Update.title, Update.site_tag,
               Update.text,
               _kind().label("kind"),
               _by_tag().label("by_tag"),
               _by_title().label("by_title"))
        .where(or_(_by_tag(), _by_title()))
        .order_by(Update.published_at, Update.news_id)
    )
    return session.execute(stmt).all()


def count_by_site_tag(session):
    """(site_tag, сколько) по всей таблице, самые частые сверху.

    Это единственный способ увидеть 18-й тег, появившийся на сайте: словарём
    тег нигде не ограничен, и новое значение приезжает в базу молча.
    """
    stmt = (
        select(Update.site_tag, func.count().label("n"))
        .group_by(Update.site_tag)
        .order_by(func.count().desc())
    )
    return session.execute(stmt).all()


def count_all(session):
    """Сколько новостей вообще лежит в таблице."""
    return session.execute(select(func.count()).select_from(Update)).scalar_one()
