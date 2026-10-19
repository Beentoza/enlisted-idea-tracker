from sqlalchemy import (
    Column, Integer, BigInteger, SmallInteger, Text, REAL, DateTime, Boolean,
    ForeignKey, UniqueConstraint, Index, text, Date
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
    embedding = Column(ARRAY(REAL), nullable=True)

    judge_candidate_ids = Column(ARRAY(Integer), nullable=True)
    judge_created_at = Column(DateTime(timezone=True), nullable=True)
    judge_model = Column(Text, nullable=True)
    judge_status = Column(Boolean, nullable=True)
    judge_retries = Column(SmallInteger, nullable=False, server_default=text("0"))
    judge_fail_reason = Column(Text, nullable=True)
    last_checked_at = Column(DateTime(timezone=True), nullable=False)

    __table_args__ = (
        UniqueConstraint("topic_id", "num", name="uq_suggestions_topic_num"),
        Index("ix_suggestions_judge_model_status", "judge_model", "judge_status"),
    )
