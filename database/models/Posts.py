from sqlalchemy import (
    Column, Integer, BigInteger, Text, DateTime,
    ForeignKey, Index,
)

from database.factory import Base


class Post(Base):
    __tablename__ = "posts"

    id = Column(Integer, primary_key=True)  # internal id
    forum_post_id = Column(BigInteger, nullable=False, unique=True)  # post['id']
    topic_id = Column(BigInteger, ForeignKey("topics.topic_id"), nullable=False, index=True)
    post_number = Column(Integer, nullable=True)  #  number in the topic


    author_user_id = Column(BigInteger, nullable=True, index=True)  # for user_id
    author_id = Column(Integer, ForeignKey("users.id"), nullable=True, index=True)  # ВНУТРЕННИЙ, резолв отложенно
    reply_to_post_number = Column(Integer, nullable=True)  # to see who answered whom


    cooked = Column(Text, nullable=True)          # HTML text
    text_clean = Column(Text, nullable=True)      # clear cooked text


    created_at = Column(DateTime(timezone=True), nullable=True, index=True)  # with tz


    like_count = Column(Integer, nullable=False, default=0)
    reads = Column(Integer, nullable=True)

    version = Column(Integer, nullable=True)      # version > 0 -> message was edited

    __table_args__ = (

        Index("ix_posts_topic_post_number", "topic_id", "post_number"),
        Index("ix_posts_author_created", "author_id", "created_at"),
    )
