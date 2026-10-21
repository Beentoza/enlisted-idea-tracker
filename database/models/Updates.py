from sqlalchemy import Column, Integer, Text, CheckConstraint, Boolean, SmallInteger, DateTime
from sqlalchemy import text as sa_text
from sqlalchemy.dialects.postgresql import JSONB

from database.factory import Base


class Update(Base):

    __tablename__ = "updates"

    # id новости с сайта; автоинкремента нет — ключ чужой, как topics.topic_id
    news_id = Column(Integer, primary_key=True, autoincrement=False)
    title = Column(Text, nullable=False)
    # плоский текст, абзацы разделены "\n"
    text = Column(Text, nullable=False)
    # тег САЙТА как есть; NULL = тега на странице нет
    site_tag = Column(Text, nullable=True)
    # НАШ тег; NULL = не разбирали или ни один ярлык не подошёл
    our_tag = Column(Text, nullable=True)
    # [{"url": абсолютный, "caption": подпись или null}], порядок = порядок в статье
    # server_default именно sa_text(): голая строка рендерится ЛИТЕРАЛОМ, и
    # "'[]'::jsonb" уезжает в DDL как '[]''::jsonb' — Postgres роняет ALTER
    images = Column(JSONB, nullable=False, default=list,
                    server_default=sa_text("'[]'::jsonb"))
    published_at = Column(DateTime(timezone=True), nullable=False)
    status = Column(Boolean, nullable=True)
    retries = Column(SmallInteger, nullable=True, default=0)
    took_at = Column(DateTime(timezone=True), nullable=True)
    __table_args__ = (
        CheckConstraint("site_tag <> ''", name="ck_updates_site_tag_not_empty"),
        CheckConstraint("our_tag <> ''", name="ck_updates_our_tag_not_empty"),
        # только массив: объект или строка в этой колонке означали бы, что
        # писал не краул, и порядок картинок потерян
        CheckConstraint("jsonb_typeof(images) = 'array'",
                        name="ck_updates_images_is_array"),
    )
