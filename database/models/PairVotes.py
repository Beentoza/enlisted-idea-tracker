from sqlalchemy import Column, Integer, BigInteger, Boolean, DateTime, UniqueConstraint, func
from sqlalchemy.dialects.postgresql import UUID

from database.factory import Base


class PairVote(Base):
    """A visitor's verdict on one idea <-> patch note match the LLM judge made: right or wrong.

    Keyed by (suggestion_id, patchnote_id), not by suggestion_patchnote.id: the import scripts own
    that table and re-judging recreates its rows with new ids, while the idea and the line keep theirs.
    No foreign keys for the same reason, a re-import must not be blocked by votes or cascade them away.
    """
    __tablename__ = "pair_votes"
    # one vote per visitor per pair; its index also serves the per-pair counts (leading columns)
    __table_args__ = (UniqueConstraint("suggestion_id", "patchnote_id", "visitor_id"),)

    id = Column(BigInteger, primary_key=True)
    suggestion_id = Column(Integer, nullable=False)
    patchnote_id = Column(Integer, nullable=False)
    visitor_id = Column(UUID(as_uuid=True), nullable=False) # the visitor_id cookie, see middleware.track_visits
    correct = Column(Boolean, nullable=False) # True = the idea really is what the line did
    voted_at = Column(DateTime(timezone=True), nullable=False, server_default=func.now()) # last change
