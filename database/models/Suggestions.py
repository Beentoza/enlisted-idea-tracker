from sqlalchemy import (
    Column, Integer, BigInteger, SmallInteger, Text,
    ForeignKey, UniqueConstraint
)
from sqlalchemy.dialects.postgresql import ARRAY

from database.factory import Base


class Suggestion(Base):
    """Одна идея, вырезанная LLM из темы раздела предложений (шаг 6 «архитектора»).

    Единица работы модели — ТЕМА, единица хранения — ИДЕЯ: одна тема даёт
    от нуля до N строк. Тема без просьб («НЕТ ИДЕЙ») строк не оставляет вовсе,
    поэтому «тема не разобрана» и «тема разобрана, идей нет» по одной этой
    таблице не различаются — признак разбора живёт на стороне темы, не тут.

    У предложений своей структуры нет (`<li>` только у 19% тем), поэтому нарезка
    и есть полноценный запрос к модели, а не split по строкам.
    """

    __tablename__ = "suggestions"

    id = Column(Integer, primary_key=True)
    topic_id = Column(BigInteger, ForeignKey("topics.topic_id", name="fk_suggestions_topic"),
                      nullable=False)
    num = Column(SmallInteger, nullable=False)
    suggestion = Column(Text, nullable=False)
    patchnote_ids = Column(ARRAY(Integer), nullable=True)
    anchor = Column(Text, nullable=True)

    __table_args__ = (
        UniqueConstraint("topic_id", "num", name="uq_suggestions_topic_num"),
    )
