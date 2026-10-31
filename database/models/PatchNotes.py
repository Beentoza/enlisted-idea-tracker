from sqlalchemy import (
    Column, Integer, SmallInteger, Text, REAL,
    ForeignKey, ForeignKeyConstraint, UniqueConstraint, Boolean, false
)

from sqlalchemy.dialects.postgresql import ARRAY

from database.base import Base


class PatchNote(Base):

    __tablename__ = "patch_notes"

    id = Column(Integer, primary_key=True)
    patchnote_topic_id = Column(Integer, ForeignKey("updates.news_id", name="fk_patch_notes_update"),
                                nullable=False)
    num = Column(SmallInteger, nullable=False)
    source = Column(Text, nullable=False)
    source_id = Column(Text, nullable=False)
    proof = Column(Text, nullable=False)
    type = Column(Text, nullable=False)
    scope = Column(Text, nullable=True)
    change = Column(Text, nullable=False)
    patchnote = Column(Text, nullable=False)
    flag = Column(Text, nullable=True)
    embedding = Column(ARRAY(REAL), nullable=True)
    qwen_embedding = Column(ARRAY(REAL), nullable=True)
    checked = Column(Boolean, nullable=False, server_default=false())
    __table_args__ = (
        UniqueConstraint("patchnote_topic_id", "num",
                         name="uq_patch_notes_topic_num"),
        ForeignKeyConstraint(
            ["patchnote_topic_id", "source", "source_id"],
            ["patch_blocks.news_id", "patch_blocks.source", "patch_blocks.source_id"],
            name="fk_patch_notes_block",
        ),
    )
