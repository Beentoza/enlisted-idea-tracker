from sqlalchemy import (
    Column, Integer, SmallInteger, Text, DateTime, ForeignKey, Date, Boolean, ARRAY
)
from sqlalchemy.dialects.postgresql import JSONB

from database.factory import Base


class AuthorMonth(Base):
    __tablename__ = "author_month"

    id = Column(Integer, primary_key=True)
    author_id = Column(Integer, ForeignKey("users.id"), nullable=True, index=True)
    created_at = Column(DateTime(timezone=True), nullable=True)
    year_month = Column(Date, nullable=True)
    post_count = Column(SmallInteger, nullable=True)
    char_sum = Column(Integer, nullable=True) # нужно понять, что это такое ид ля чего ИИ хотел добавить
    tokens_input = Column(Integer, nullable=True) # tokens input
    tokens_output = Column(Integer, nullable=True) # tokens output
    model = Column(Text, nullable=True)
    status = Column(Boolean, nullable=True)
    retries = Column(SmallInteger, nullable=True)
    summary = Column(Text, nullable=True)
    themes = Column(JSONB, nullable=True)


