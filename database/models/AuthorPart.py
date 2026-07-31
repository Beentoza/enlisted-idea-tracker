from sqlalchemy import (
    Column, Integer, BigInteger, SmallInteger, Text, DateTime,
    ForeignKey, Boolean, UniqueConstraint, text
)
from sqlalchemy.dialects.postgresql import JSONB

from database.factory import Base


class AuthorPart(Base):
    """Часть ячейки author_month = ЕДИНИЦА РАБОТЫ листового прохода.

    Одна строка = один запрос к модели. Часть есть у КАЖДОЙ ячейки, включая
    40-постовую (у неё она одна) — чтобы у конвейера был один путь, а не два
    («ячейка целиком» и «ячейка по кускам»).

    id — это и есть cell_id, который уходит в модель. post_tag.theme хранит
    локальный id темы ВНУТРИ части, поэтому без post_tag.part_id он неразрешим.

    Владельцы колонок: model/status/retries/themes/summary пишет ЛИСТ.
    Одноимённые колонки author_month пишет REDUCE — двух владельцев у одной
    колонки нет.
    """

    __tablename__ = "author_part"

    id = Column(Integer, primary_key=True)
    author_month_id = Column(Integer, ForeignKey("author_month.id"), nullable=False)
    part_no = Column(SmallInteger, nullable=False)      # 1..part_total
    part_total = Column(SmallInteger, nullable=False)   # N, чтобы reduce не пересчитывал

    # Границы части ДЛЯ АУДИТА И ПЕРЕВЫВОДА: наименьший и наибольший
    # forum_post_id внутри части. Имена говорят именно это, а не «первый и
    # последний по порядку» — forum_post_id внутри ячейки не строго растёт с
    # created_at. В рантайме их никто не читает: посты части собираются
    # WHERE part_id = :id, а не BETWEEN.
    min_post_id = Column(BigInteger, nullable=False)
    max_post_id = Column(BigInteger, nullable=False)

    post_count = Column(SmallInteger, nullable=False)
    # бюджет части — по этим двум работают предикаты полос в селекторах.
    # Считаются той же формулой, что и у author_month (recalc_author_month_tokens.sql).
    tokens_input = Column(Integer, nullable=False)
    tokens_output = Column(Integer, nullable=False)

    # состояние запроса — как в author_month. created_at ставит раннер в момент
    # запроса (у author_month он NULL у необработанных ячеек).
    created_at = Column(DateTime(timezone=True), nullable=True)
    model = Column(Text, nullable=True)
    status = Column(Boolean, nullable=True)
    # NOT NULL DEFAULT 0: раннер отбирает части предикатом retries = 0,
    # и NULL в этой колонке молча выкинул бы часть из отбора.
    retries = Column(SmallInteger, nullable=False, server_default=text("0"))

    summary = Column(Text, nullable=True)
    themes = Column(JSONB, nullable=True)  # обнулять только sqlalchemy.null(), не None

    __table_args__ = (
        UniqueConstraint("author_month_id", "part_no", name="uq_author_part_month_no"),
        # Мишень составного FK из theme_source. Без неё в theme_source можно
        # записать part_id одной ячейки с author_month_id другой, и СУБД это
        # пропустит — а таблица выбиралась вместо JSONB ровно затем, чтобы
        # согласованность держала СУБД, а не питоновский валидатор.
        UniqueConstraint("id", "author_month_id", name="uq_author_part_id_month"),
    )
