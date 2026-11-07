from sqlalchemy import Column, Integer, Text, ForeignKey, UniqueConstraint, ARRAY, REAL

from database.base import Base


class SuggestionTranslation(Base):
    """
    All russian ideas should be translated into english
    Because for matching similar suggestions, we should translate the text and go through embedding once again
    Because difference of embedded Russian and English text is huge, also TF-IDF works better on the same language

    """
    __tablename__ = "suggestion_translations"

    id = Column(Integer, primary_key=True)
    qwen_embedding_en = Column(ARRAY(REAL), nullable=True)
    suggestion_id = Column(Integer, ForeignKey("suggestions.id", name="fk_suggestion_translations_suggestion"), nullable=False)
    language = Column(Text, nullable=False)
    text = Column(Text, nullable=False)
    model = Column(Text, nullable=False)

    __table_args__ = (
        UniqueConstraint("suggestion_id", "language", name="uq_suggestion_translations_language"),
    )
