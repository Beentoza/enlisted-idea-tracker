from sqlalchemy import (
    Column, Integer,
    ForeignKey, UniqueConstraint, REAL, DateTime, text, CheckConstraint
)

from database.base import Base



class SuggestionSimilarCandidate(Base):
    __tablename__ = "suggestion_similar_candidate"

    id = Column(Integer, primary_key=True)
    suggestion_id = Column(Integer, ForeignKey("suggestions.id", name="fk_suggestion_candidate_suggestion"),
                           nullable=False)
    candidate_id = Column(Integer, ForeignKey("suggestions.id", name="fk_suggestion_candidate_candidate"),
                          nullable=False)
    ce_score = Column(REAL, nullable=True)
    created_at = Column(DateTime(timezone=True), nullable=False, server_default=text("now()"))

    __table_args__ = (
        UniqueConstraint("suggestion_id", "candidate_id", name="uq_suggestion_similar_candidates_pair"),
        CheckConstraint("suggestion_id <> candidate_id", name="ck_suggestions_similar_candidate_not_self"),
    )
