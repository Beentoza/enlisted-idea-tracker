from sqlalchemy import Column, Integer, Text, ForeignKey, UniqueConstraint

from database.base import Base


class SuggestionTranslation(Base):
    __tablename__ = "suggestion_translations"

    id = Column(Integer, primary_key=True)
    suggestion_id = Column(Integer, ForeignKey("suggestions.id", name="fk_suggestion_translations_suggestion"), nullable=False)
    language = Column(Text, nullable=False)
    text = Column(Text, nullable=False)
    model = Column(Text, nullable=False)

    __table_args__ = (
        UniqueConstraint("suggestion_id", "language", name="uq_suggestion_translations_language"),
    )
