from sqlalchemy import (
    Column, Integer, BigInteger, Text, DateTime,
    ForeignKey, SmallInteger
)

from database.factory import Base


class PostTag(Base):
    __tablename__ = "post_tag"
    id = Column(Integer, primary_key=True)
    forum_post_id = Column(BigInteger, nullable=False, unique=True)
    author_id = Column(Integer, ForeignKey("users.id"), nullable=False, index=True)
    text_clean = Column(Text, nullable=False)    # в таблице только валидные посты: NULL нет
    created_at = Column(DateTime(timezone=True), nullable=True, index=True)
    tag = Column(Text, nullable=True)
    theme = Column(SmallInteger, nullable=True)  # id темы своей ячейки, 0 = ни к одной
    fit = Column(Text, nullable=True)            # core / related / none
