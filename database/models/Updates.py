from sqlalchemy import Column, Integer, Text, CheckConstraint, Boolean, SmallInteger, DateTime, Index, UniqueConstraint
from sqlalchemy import text as sa_text
from sqlalchemy.dialects.postgresql import JSONB

from database.base import Base


class Update(Base):

    __tablename__ = "updates"

    id = Column(Integer, primary_key=True)
    # news id from the site; no autoincrement, the key is external, like topics.topic_id
    news_id = Column(Integer, nullable=False, autoincrement=False)
    lang = Column(Text, nullable=False, server_default="ru")
    title = Column(Text, nullable=False)
    # plain text, paragraphs separated by "\n"
    text = Column(Text, nullable=False)
    # the site's own tag as is; NULL = the page has no tag
    site_tag = Column(Text, nullable=True)
    # our tag; NULL = not classified yet or no label fit
    our_tag = Column(Text, nullable=True)
    # [{"url": absolute, "caption": caption or null}], order = order in the article
    # server_default must be sa_text(): a bare string is rendered as a literal, and
    # "'[]'::jsonb" ends up in DDL as '[]''::jsonb', which makes Postgres fail the ALTER
    images = Column(JSONB, nullable=False, default=list,
                    server_default=sa_text("'[]'::jsonb"))
    published_at = Column(DateTime(timezone=True), nullable=False)
    status = Column(Boolean, nullable=True)
    retries = Column(SmallInteger, nullable=True, default=0)
    took_at = Column(DateTime(timezone=True), nullable=True)
    __table_args__ = (
        UniqueConstraint("lang", "news_id", name="uq_updates_lang_news_id"),
        Index("ix_updates_lang_latest", "lang", published_at.desc(), news_id.desc()),
        CheckConstraint("lang IN ('ru', 'en')", name="ck_updates_lang"),
        CheckConstraint("site_tag <> ''", name="ck_updates_site_tag_not_empty"),
        CheckConstraint("our_tag <> ''", name="ck_updates_our_tag_not_empty"),
        # arrays only: an object or a string here would mean something other
        # than the crawl wrote it, and the image order is lost
        CheckConstraint("jsonb_typeof(images) = 'array'",
                        name="ck_updates_images_is_array"),
    )
