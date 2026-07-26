from sqlalchemy import Column, Integer, SmallInteger, ForeignKey, String
from sqlalchemy.dialects.postgresql import ARRAY, JSONB
from sqlalchemy.orm import relationship
from database.factory import Base

class PostHostility(Base):
    __tablename__ = "post_hostility"

    id = Column(Integer, primary_key=True)
    challenge = Column(SmallInteger, nullable=False, default=0)
    condescend = Column(SmallInteger, nullable=False, default=0)
    dismiss = Column(SmallInteger, nullable=False, default=0)
    bang = Column(SmallInteger, nullable=False, default=0)
    you_q_raw = Column(JSONB, nullable=False, default=list)
    mock_dev = Column(SmallInteger, nullable=False, default=0)
    n_chars = Column(Integer, nullable=False, default=0)

    author_id = Column(Integer, ForeignKey("users.id"), nullable=False, index=True)
    author = relationship("User", back_populates="traits")