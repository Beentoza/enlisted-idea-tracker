from sqlalchemy import (
    Column, Integer, SmallInteger, ForeignKey, Date, UniqueConstraint
)

from database.factory import Base


class AuthorMonth(Base):
    __tablename__ = "author_month"

    id = Column(Integer, primary_key=True)
    author_id = Column(Integer, ForeignKey("users.id"), nullable=True, index=True)
    year_month = Column(Date, nullable=True)
    post_count = Column(SmallInteger, nullable=True)

    __table_args__ = (
        UniqueConstraint("author_id", "year_month", name="uq_author_year_month_id"),
    )