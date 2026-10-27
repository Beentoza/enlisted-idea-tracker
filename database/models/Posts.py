from sqlalchemy import (
    Column, Integer, BigInteger, SmallInteger, Text, DateTime,
    ForeignKey, Index,
)

from database.factory import Base


class Post(Base):
    __tablename__ = "posts"

    id = Column(Integer, primary_key=True)  # internal id
    forum_post_id = Column(BigInteger, nullable=False, unique=True)  # post['id']
    topic_id = Column(BigInteger, ForeignKey("topics.topic_id"), nullable=False, index=True)
    post_number = Column(Integer, nullable=True)  # number in the topic


    author_user_id = Column(BigInteger, nullable=True, index=True)  # forum user id, joins with users.user_id
    reply_to_post_number = Column(Integer, nullable=True)  # to see who answered whom


    cooked = Column(Text, nullable=True)          # HTML text
    text_clean = Column(Text, nullable=True)      # plain text of cooked, without quotes


    created_at = Column(DateTime(timezone=True), nullable=True, index=True)


    like_count = Column(Integer, nullable=False, default=0)
    reads = Column(Integer, nullable=True)

    version = Column(Integer, nullable=True)      # version > 0 -> message was edited

    # The part in which the post is sent to the model. Set once by the planner
    # before the run; theme cannot be resolved without it (theme 3 of which
    # part?). NULL = the post is outside the corpus or not split into parts yet.
    part_id = Column(Integer, ForeignKey("author_part.id"), nullable=True, index=True)
    tag = Column(Text, nullable=True)
    theme = Column(SmallInteger, nullable=True)  # theme id within the post's own part, 0 = none
    fit = Column(Text, nullable=True)            # core / related / none

    __table_args__ = (

        Index("ix_posts_topic_post_number", "topic_id", "post_number"),
        Index("ix_posts_author_created", "author_user_id", "created_at"),
    )
