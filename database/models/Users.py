from sqlalchemy import (
    Column, Integer, SmallInteger, BigInteger, Text, Boolean, DateTime, Float, UniqueConstraint,
)

from database.base import Base


class User(Base):
    __tablename__ = "users"

    forum = Column(Text, nullable=False, server_default="ru")

    id = Column(Integer, primary_key=True)
    user_id = Column(BigInteger, nullable=False, index=True)
    username = Column(Text, nullable=True)
    avatar_template = Column(Text, nullable=True)
    created_at = Column(DateTime(timezone=True), nullable=True, index=True)
    last_seen_at = Column(DateTime(timezone=True), nullable=True, index=True)


    hidden = Column(Boolean, nullable=True)
    primary_group_name = Column(Text, nullable=True)

    # Wrapped
    wrapped_eligible = Column(Boolean, nullable=True)
    wrapped_checked_at = Column(DateTime(timezone=True), nullable=True)
    harsh_share = Column(Float, nullable=True)
    friendly_share = Column(Float, nullable=True)
    harsh_score = Column(SmallInteger, nullable=True)
    friendly_score = Column(SmallInteger, nullable=True)
    mock_dev_share = Column(Float, nullable=True)
    mock_dev_score = Column(SmallInteger, nullable=True)
    topic_count = Column(Integer, nullable=True)
    post_count = Column(Integer, nullable=True)
    likes_per_post = Column(Float, nullable=True)
    topic_score = Column(SmallInteger, nullable=True)
    post_score = Column(SmallInteger, nullable=True)
    like_score = Column(SmallInteger, nullable=True)
    idea_count = Column(Integer, nullable=True)
    idea_uniqueness = Column(Float, nullable=True)
    creativity_score = Column(SmallInteger, nullable=True)


    pixelstorm_id = Column(Text, nullable=True)

    site_hidden = Column(Boolean, nullable=False, server_default="false") # True hides the user on the website

    __table_args__ = (
        UniqueConstraint("forum", "user_id", name="uq_users_forum_user_id"),
        UniqueConstraint("id", "forum", "user_id", name="uq_users_identity"),
    )
