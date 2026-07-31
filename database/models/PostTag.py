from sqlalchemy import (
    Column, Integer, BigInteger, Text, DateTime,
    ForeignKey, SmallInteger
)

from database.factory import Base


class PostTag(Base):
    __tablename__ = "post_tag"
    id = Column(Integer, primary_key=True)
    forum_post_id = Column(BigInteger, nullable=False, unique=True)
    author_id = Column(Integer, ForeignKey("users.id"), nullable=False, index=True)
    text_clean = Column(Text, nullable=False)    # в таблице только валидные посты: NULL нет
    created_at = Column(DateTime(timezone=True), nullable=True, index=True)
    # часть, в которой пост уходит в модель. Проставляет ПЛАНИРОВЩИК один раз,
    # до старта прогона — без него post_tag.theme неразрешим (третья тема какой
    # из десяти частей?). nullable только потому, что колонка добавлена к
    # 818 306 уже существующим строкам; после плановика NULL быть не должно.
    part_id = Column(Integer, ForeignKey("author_part.id"), nullable=True, index=True)
    tag = Column(Text, nullable=True)
    theme = Column(SmallInteger, nullable=True)  # id темы СВОЕЙ ЧАСТИ, 0 = ни к одной
    fit = Column(Text, nullable=True)            # core / related / none
