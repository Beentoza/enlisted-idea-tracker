import enum

from sqlalchemy import (
    Column, Integer, BigInteger, SmallInteger, Text, Boolean, DateTime,
    ForeignKey, Enum as SAEnum, text,
)
from sqlalchemy.dialects.postgresql import ARRAY

from database.factory import Base


class TopicStatus(str, enum.Enum):
    """Жизненный цикл темы одним значением вместо трёх булевых флагов.

    Флаги форума closed/archived сворачиваем сюда по «силе»: archived — самый
    сильный (тема ушла в архив, read-only), потом closed (закрыта для ответов),
    иначе open. Так тема не может «одновременно closed и archived» разъехаться на
    две колонки. visible и pinned — ОРТОГОНАЛЬНЫ статусу, поэтому они отдельными
    полями (unlisted, pinned_at), а не тут.
    """
    OPEN = "open"
    CLOSED = "closed"
    ARCHIVED = "archived"

    @classmethod
    def from_flags(cls, closed, archived):
        """data['closed'] + data['archived'] → одно значение. archived сильнее
        closed (архивная тема и так read-only), иначе closed, иначе open."""
        if archived:
            return cls.ARCHIVED
        if closed:
            return cls.CLOSED
        return cls.OPEN


class Topic(Base):
    """Тема форума. Одна строка = один тред.

    Нужна, чтобы летопись показывала НАЗВАНИЕ треда, а не «тема №48213», давала
    метрики темы (просмотры/лайки/участники) и восстанавливала URL из slug.

    topic_id — это ФОРУМНЫЙ id темы (не автоинкремент): его отдаёт Discourse
    (data['id']), на него ссылаются посты и из него строится URL
    /t/{slug}/{topic_id}.
    """
    __tablename__ = "topics"

    # --- идентификация и контент -------------------------------------------
    topic_id = Column(BigInteger, primary_key=True)   # data['id'], форумный id, НЕ autoincrement
    title = Column(Text, nullable=True)               # data['title'] (fancy_title не храним — дубль)
    slug = Column(Text, nullable=True)                # data['slug'], для восстановления URL
    category_id = Column(Integer, nullable=True, index=True)  # data['category_id']
    tags = Column(ARRAY(Text), nullable=True)         # data['tags'], Postgres text[]

    # --- автор --------------------------------------------------------------
    # Два id автора (осознанная денормализация под инкрементальный краул):
    #  author_user_id — ФОРУМНЫЙ id (data['user_id'] == details.created_by.id),
    #    durable natural key, БЕЗ FK. Пишется на крауле «бесплатно». По нему идёт
    #    батч-резолв и по нему же можно ПЕРЕрезолвить, если юзер завёлся позже.
    #  author_id — ВНУТРЕННИЙ users.id (FK), как posts.author_id. Проставляет
    #    отдельный проход resolve_topic_authors (UPDATE ... FROM users). Всегда
    #    либо внутренний id, либо NULL — форумного тут не бывает. NULL при
    #    author_user_id IS NOT NULL = юзера ещё нет в users (дорезолвится потом).
    author_user_id = Column(BigInteger, nullable=True, index=True)
    author_id = Column(Integer, ForeignKey("users.id"), nullable=True, index=True)

    # --- время --------------------------------------------------------------
    created_at = Column(DateTime(timezone=True), nullable=True)       # data['created_at']
    last_posted_at = Column(DateTime(timezone=True), nullable=True)   # data['last_posted_at']

    # --- метрики ------------------------------------------------------------
    posts_count = Column(Integer, nullable=True)        # data['posts_count']
    reply_count = Column(Integer, nullable=True)        # data['reply_count']
    # data['highest_post_number']: макс. номер поста, номера не переиспользуются,
    # поэтому (highest_post_number - posts_count) ~ оценка удалённых/скрытых постов
    highest_post_number = Column(Integer, nullable=True)
    like_count = Column(Integer, nullable=True)         # data['like_count']
    views = Column(Integer, nullable=True)              # data['views']
    participant_count = Column(Integer, nullable=True)  # data['participant_count']
    word_count = Column(Integer, nullable=True)         # data['word_count']

    # --- статус -------------------------------------------------------------
    # closed/archived → один Enum (см. TopicStatus). visible и pinned — отдельно,
    # они ортогональны жизненному циклу.
    status = Column(
        # values_callable → в БД лежат .value ('open'/'closed'/'archived'), а не
        # имена членов ('OPEN'). Должно совпадать с типом topic_status в миграции.
        SAEnum(TopicStatus, name="topic_status",
               values_callable=lambda e: [m.value for m in e]),
        nullable=True,
    )
    pinned_at = Column(DateTime(timezone=True), nullable=True)  # data['pinned_at]; NULL = не пинилась

    # --- нарезка на предложения (шаг 6 «архитектора») -----------------------
    # Состояние запроса к модели, у которого единица работы — ТЕМА, а результат
    # лежит в suggestions. Здесь, а не в suggestions, потому что у провалившейся
    # темы идей нет вовсе, и записать её состояние было бы некуда; заодно это
    # единственный способ отличить «разобрана, просьб не нашлось» (cut_status
    # True, строк ноль) от «ещё не бралась».
    #
    # Отдельного значения in_progress НЕТ и не нужно: три состояния собираются
    # из пары колонок, как у author_part —
    #   свободна  cut_model IS NULL AND cut_status IS NULL AND cut_retries = 0
    #   в работе  cut_model IS NOT NULL AND cut_status IS NULL
    #   закрыта   cut_status IS NOT NULL
    # плюс cut_started_at даёт сметателю четвёртое: «в работе дольше таймаута».
    # Статус-строкой этого не выразить — она не отличает живой запрос от
    # процесса, который умер посреди него.
    #
    # Перекраул темы эти колонки НЕ трогает: db_topic.add_topic перечисляет поля
    # явно, и cut_* нет ни в values, ни в set_ ON CONFLICT.
    cut_model = Column(Text, nullable=True)                        # он же признак застолбления
    cut_started_at = Column(DateTime(timezone=True), nullable=True)  # когда ушла в модель; created_at занят
    cut_status = Column(Boolean, nullable=True)
    # NOT NULL DEFAULT 0: отбор идёт предикатом cut_retries = 0, NULL молча
    # выкинул бы тему из отбора.
    cut_retries = Column(SmallInteger, nullable=False, server_default=text("0"))
