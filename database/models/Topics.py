import enum

from sqlalchemy import (
    Column, Integer, BigInteger, SmallInteger, Text, Boolean, DateTime,
    Enum as SAEnum, text, UniqueConstraint, ForeignKeyConstraint,
)
from sqlalchemy.dialects.postgresql import ARRAY

from database.base import Base


class TopicStatus(str, enum.Enum):
    """Topic lifecycle as one value instead of several boolean flags.

    The forum's closed/archived flags are folded in by strength: archived is
    the strongest (the topic is archived, read-only), then closed (no new
    replies), otherwise open. This way a topic cannot end up "closed and
    archived at once" across two columns. visible and pinned are orthogonal to
    the status, so they are separate fields (unlisted, pinned_at).
    """
    OPEN = "open"
    CLOSED = "closed"
    ARCHIVED = "archived"

    @classmethod
    def from_flags(cls, closed, archived):
        """data['closed'] + data['archived'] → one value. archived wins over
        closed (an archived topic is read-only anyway), then closed, then open."""
        if archived:
            return cls.ARCHIVED
        if closed:
            return cls.CLOSED
        return cls.OPEN


class Topic(Base):
    """A forum topic. One row is one thread.

    Lets the output show the thread title instead of a bare topic number,
    provides topic metrics (views/likes/participants) and rebuilds the URL
    from the slug.

    topic_id is the forum's own topic id (not autoincrement): Discourse returns
    it as data['id'], posts reference it, and the URL /t/{slug}/{topic_id} is
    built from it.
    """
    __tablename__ = "topics"

    forum = Column(Text, nullable=False, server_default="ru")

    # --- identity and content ----------------------------------------------
    id = Column(BigInteger, primary_key=True, autoincrement=True)
    author_id = Column(Integer, nullable=True, index=True)
    topic_id = Column(BigInteger, nullable=False, autoincrement=False)   # data['id'], forum id, not autoincrement
    title = Column(Text, nullable=True)               # data['title'] (fancy_title is a duplicate, not stored)
    slug = Column(Text, nullable=True)                # data['slug'], to rebuild the URL
    category_id = Column(Integer, nullable=True, index=True)  # data['category_id']
    tags = Column(ARRAY(Text), nullable=True)         # data['tags'], Postgres text[]

    # --- author -------------------------------------------------------------
    #  author_user_id is the forum user id (data['user_id'] == details.created_by.id),
    #    a durable natural key without a FK. The crawl gets it for free; it joins
    #    with users.user_id.
    author_user_id = Column(BigInteger, nullable=True, index=True)

    # --- time ---------------------------------------------------------------
    created_at = Column(DateTime(timezone=True), nullable=True)       # data['created_at']
    last_posted_at = Column(DateTime(timezone=True), nullable=True)   # data['last_posted_at']

    # --- metrics ------------------------------------------------------------
    posts_count = Column(Integer, nullable=True)        # data['posts_count']
    reply_count = Column(Integer, nullable=True)        # data['reply_count']
    # data['highest_post_number']: the largest post number; numbers are never reused,
    # so (highest_post_number - posts_count) estimates deleted/hidden posts
    highest_post_number = Column(Integer, nullable=True)
    like_count = Column(Integer, nullable=True)         # data['like_count']
    views = Column(Integer, nullable=True)              # data['views']
    participant_count = Column(Integer, nullable=True)  # data['participant_count']
    word_count = Column(Integer, nullable=True)         # data['word_count']

    # --- status -------------------------------------------------------------
    # closed/archived → one Enum (see TopicStatus). visible and pinned are kept
    # separately, they are orthogonal to the lifecycle.
    status = Column(
        # values_callable → the DB stores .value ('open'/'closed'/'archived'), not
        # member names ('OPEN'). Must match the topic_status type in the migration.
        SAEnum(TopicStatus, name="topic_status",
               values_callable=lambda e: [m.value for m in e]),
        nullable=True,
    )
    pinned_at = Column(DateTime(timezone=True), nullable=True)  # data['pinned_at']; NULL = never pinned

    cut_tokens_input = Column(Integer, nullable=True)
    cut_tokens_output = Column(Integer, nullable=True)
    cut_started_at = Column(DateTime(timezone=True), nullable=True)
    cut_model = Column(Text, nullable=True)
    cut_status = Column(Boolean, nullable=True)
    cut_retries = Column(SmallInteger, nullable=False, server_default=text("0"))
    cut_fail_reason = Column(Text, nullable=True)
    cut_dropped_ideas = Column(SmallInteger, nullable=False, server_default=text("0"))
    __table_args__ = (
        UniqueConstraint("forum", "topic_id", name="uq_topics_forum_topic_id"),
        UniqueConstraint("id", "forum", name="uq_topics_identity"),
        ForeignKeyConstraint(["author_id", "forum", "author_user_id"],
                             ["users.id", "users.forum", "users.user_id"],
                             name="fk_topics_author_identity"),
    )
