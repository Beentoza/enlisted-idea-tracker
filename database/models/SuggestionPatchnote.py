from sqlalchemy import (
    Column, Integer, Text,
    ForeignKey, UniqueConstraint
)

from database.factory import Base


class SuggestionPatchnote(Base):
    __tablename__ = "suggestion_patchnote"

    id = Column(Integer, primary_key=True)
    suggestion_id = Column(Integer, ForeignKey("suggestions.id", name="fk_suggestion_patchnote_suggestion"),
                           nullable=False)
    patchnote_id = Column(Integer, ForeignKey("patch_notes.id", name="fk_suggestion_patchnote_patchnote"),
                          nullable=False, index=True)
    relation = Column(Text, nullable=False)
    scope = Column(Text, nullable=False)
    judge_expl = Column(Text, nullable=False)

    __table_args__ = (
        UniqueConstraint("suggestion_id", "patchnote_id", name="uq_suggestion_patchnote_pair"),
    )
