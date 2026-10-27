from sqlalchemy import (
    Column, Integer, BigInteger, SmallInteger, Text, DateTime,
    ForeignKey, Boolean, UniqueConstraint, text
)
from sqlalchemy.dialects.postgresql import JSONB

from database.factory import Base


class AuthorPart(Base):
    """A part of an author_month cell: the unit of work of the leaf pass.

    One row is one model request. Every cell has at least one part, even a
    small cell that fits in a single request, so the pipeline has one code
    path instead of two ("whole cell" and "cell in pieces").

    id is the cell_id sent to the model. posts.theme stores a theme id local
    to the part, so it can only be resolved together with posts.part_id.

    model/status/retries/themes/summary are written by the leaf pass.
    """

    __tablename__ = "author_part"

    id = Column(Integer, primary_key=True)
    author_month_id = Column(Integer, ForeignKey("author_month.id"), nullable=False)
    part_no = Column(SmallInteger, nullable=False)

    # Part bounds for auditing and re-deriving: the smallest and largest
    # forum_post_id in the part. They are min/max, not "first and last in
    # order", because forum_post_id does not strictly grow with created_at.
    # Nothing reads them at runtime: a part's posts are fetched with
    # WHERE part_id = :id, not BETWEEN.
    min_post_id = Column(BigInteger, nullable=False)
    max_post_id = Column(BigInteger, nullable=False)

    post_count = Column(SmallInteger, nullable=False)
    # Token budget of the part, computed by annotation/pre_run.py; the lane
    # predicates in the selectors use these two.
    tokens_input = Column(Integer, nullable=False)
    tokens_output = Column(Integer, nullable=False)

    # Request state. The runner sets created_at when it sends the request;
    # it is NULL while the part is unclaimed.
    created_at = Column(DateTime(timezone=True), nullable=True)
    model = Column(Text, nullable=True)
    status = Column(Boolean, nullable=True)
    # NOT NULL DEFAULT 0: the selector compares retries with MAX_PART_RETRIES,
    # and a NULL here would silently drop the part from the selection.
    retries = Column(SmallInteger, nullable=False, server_default=text("0"))

    summary = Column(Text, nullable=True)
    themes = Column(JSONB, nullable=True)  # clear with sqlalchemy.null(), not None

    __table_args__ = (
        UniqueConstraint("author_month_id", "part_no", name="uq_author_part_month_no"),
    )
