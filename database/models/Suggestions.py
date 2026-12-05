from sqlalchemy import (
    Column, Integer, BigInteger, SmallInteger, Text, REAL, DateTime, Boolean,
    ForeignKey, UniqueConstraint, Index, text, Date
)
from sqlalchemy.dialects.postgresql import ARRAY

from database.base import Base
from database.packed_embedding import PackedEmbedding


class Suggestion(Base):

    __tablename__ = "suggestions"

    id = Column(Integer, primary_key=True)
    topic_id = Column(BigInteger, ForeignKey("topics.id", name="fk_suggestions_topic"),
                      nullable=False)
    num = Column(SmallInteger, nullable=False)
    suggestion = Column(Text, nullable=False)
    patchnote_ids = Column(ARRAY(Integer), nullable=True)
    anchor = Column(Text, nullable=True)
    cut_late = Column(Boolean, nullable=False, server_default=text("false"))
    embedding = Column(ARRAY(REAL), nullable=True)
    qwen_embedding = Column(ARRAY(REAL), nullable=True)
    embedding_i8 = Column(PackedEmbedding(), nullable=True)
    qwen_embedding_i8 = Column(PackedEmbedding(), nullable=True)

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
