from sqlalchemy import (
    Column, Integer, BigInteger, SmallInteger, Text,
    ForeignKey, UniqueConstraint
)
from sqlalchemy.dialects.postgresql import ARRAY

from database.factory import Base


class PatchNote(Base):

    __tablename__ = "patch_notes"

    id = Column(Integer, primary_key=True)
    patchnote_topic_id = Column(Integer, ForeignKey("updates.id", name="fk_suggestions_topic"),
                                 nullable=False)
    num = Column(SmallInteger, nullable=False)
    patchnote = Column(Text, nullable=False)
    anchor = Column(Text, nullable=True)
