from sqlalchemy import (
    Column, Integer, SmallInteger, ForeignKey, Date
)

from database.factory import Base


class AuthorMonth(Base):
    __tablename__ = "author_month"

    id = Column(Integer, primary_key=True)
    author_id = Column(Integer, ForeignKey("users.id"), nullable=True, index=True)
    year_month = Column(Date, nullable=True)
    post_count = Column(SmallInteger, nullable=True)
