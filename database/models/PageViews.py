from sqlalchemy import Column, BigInteger, Text, DateTime, func
from sqlalchemy.dialects.postgresql import UUID

from database.factory import Base


class PageView(Base):
    """One row per HTML page open, written by the website's visit-tracking middleware"""
    __tablename__ = "page_views"

    id = Column(BigInteger, primary_key=True)
    route = Column(Text, nullable=False) # route template, e.g. "/player/{nickname}"
    path = Column(Text, nullable=False) # actual path, e.g. "/player/SomeNick"
    visitor_id = Column(UUID(as_uuid=True), nullable=False) # random id from the visitor_id cookie
    # where the visitor came from: a ?from= tag, an external referrer host, "(direct)",
    # or NULL for a click inside the site (not an entry)
    source = Column(Text)
    visited_at = Column(DateTime(timezone=True), nullable=False, server_default=func.now(), index=True)
