from sqlalchemy import (
    Column, Integer, BigInteger, Text, DateTime,
    ForeignKey
)

from database.factory import Base


class PostTag(Base):
    __tablename__ = "post_tag"
    id = Column(Integer, primary_key=True)
    forum_post_id = Column(BigInteger, nullable=False, unique=True)
    author_id = Column(Integer, ForeignKey("users.id"), nullable=True, index=True)
    text_clean = Column(Text, nullable=True)
    created_at = Column(DateTime(timezone=True), nullable=True, index=True)
    tag = Column(Text, nullable=True)
