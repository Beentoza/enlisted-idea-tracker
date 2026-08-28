from sqlalchemy import (
    Column, Integer, Text,
    ForeignKey, UniqueConstraint
)

from database.factory import Base


class PatchBlock(Base):

    __tablename__ = "patch_blocks"

    id = Column(Integer, primary_key=True)
    news_id = Column(Integer, ForeignKey("updates.news_id", name="fk_patch_blocks_update"),
                     nullable=False)
    source = Column(Text, nullable=False)
    source_id = Column(Text, nullable=False)
    verdict = Column(Text, nullable=False)
    note = Column(Text, nullable=True)
    body = Column(Text, nullable=True)

    __table_args__ = (
        UniqueConstraint("news_id", "source", "source_id",
                         name="uq_patch_blocks_source"),
    )
