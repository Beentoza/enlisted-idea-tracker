from sqlalchemy import (
    Column, Integer,
    ForeignKey, UniqueConstraint, REAL, DateTime, text
)

from database.factory import Base



class SuggestionCandidate(Base):
    __tablename__ = "suggestion_candidate"

    id = Column(Integer, primary_key=True)
    suggestion_id = Column(Integer, ForeignKey("suggestions.id", name="fk_suggestion_candidate_suggestion"),
                           nullable=False)
    patchnote_id = Column(Integer, ForeignKey("patch_notes.id", name="fk_suggestion_candidate_patchnote"),
                          nullable=False)
    ce_score = Column(REAL, nullable=False)
    created_at = Column(DateTime(timezone=True), nullable=False, server_default=text("now()"))

    __table_args__ = (
        UniqueConstraint("suggestion_id", "patchnote_id", name="uq_suggestion_patchnote_candidates_pair"),
    )
