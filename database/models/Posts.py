from sqlalchemy import (
    Column, Integer, SmallInteger, BigInteger, Text, Boolean, DateTime,
    ForeignKey, Index,
)
from sqlalchemy.dialects.postgresql import ARRAY

from database.factory import Base


class Post(Base):
    """Один пост форума. Одна строка = один пост. Фундамент проекта.

    Юзерские поля автора (ник, роли, группа, титул, trust_level, gaijin/pixelstorm)
    сюда НЕ дублируются — они в users (достаются джойном по author_id).

    Резолв id — как у topics: форумные id пишем сырыми на крауле, а во внутренние
    переводим отдельными проходами (resolve_post_authors / resolve_post_replies),
    потому что ссылаемая строка может быть ещё не вставлена.
    """
    __tablename__ = "posts"

    # --- идентичность / связи ----------------------------------------------
    id = Column(Integer, primary_key=True)  # свой внутренний id (autoincrement)
    forum_post_id = Column(BigInteger, nullable=False, unique=True)  # post['id'], дедуп при перекраулах
    topic_id = Column(BigInteger, ForeignKey("topics.topic_id"), nullable=False, index=True)
    post_number = Column(Integer, nullable=True)  # позиция в теме; на ней держатся пруф-ссылки

    # --- автор (зеркало topics) --------------------------------------------
    author_user_id = Column(BigInteger, nullable=True, index=True)  # ФОРУМНЫЙ post['user_id'], без FK
    author_id = Column(Integer, ForeignKey("users.id"), nullable=True, index=True)  # ВНУТРЕННИЙ, резолв отложенно

    # --- ответ (на что отвечает) -------------------------------------------
    # В пейлоаде НЕТ глобального id родителя — только его номер в ТОМ ЖЕ топике.
    # Поэтому храним номер сырым, а внутренний id родителя резолвим по паре
    # (topic_id, post_number) отдельным проходом resolve_post_replies.
    reply_to_post_number = Column(Integer, nullable=True)  # post['reply_to_post_number'], topic-scoped
    reply_to_id = Column(Integer, ForeignKey("posts.id"), nullable=True, index=True)  # ВНУТРЕННИЙ id родителя

    # --- контент ------------------------------------------------------------
    cooked = Column(Text, nullable=True)          # post['cooked'] — HTML-сырьё (источник правды)
    text_clean = Column(Text, nullable=True)      # производное: cooked без aside.quote → get_text()
    quoted_users = Column(ARRAY(Text), nullable=True)  # производное: data-username из aside.quote

    # --- время --------------------------------------------------------------
    created_at = Column(DateTime(timezone=True), nullable=True, index=True)  # tz-aware сразу
    updated_at = Column(DateTime(timezone=True), nullable=True)              # >created_at = пост правился

    # --- метрики ------------------------------------------------------------
    like_count = Column(Integer, nullable=False, default=0)  # actions_summary id==2, иначе 0
    reply_count = Column(Integer, nullable=True)             # post['reply_count']
    quote_count = Column(Integer, nullable=True)             # post['quote_count']
    reads = Column(Integer, nullable=True)                   # post['reads']
    score = Column(Integer, nullable=True)                   # post['score'] — «нашумел», прокси заметности
    incoming_link_count = Column(Integer, nullable=True)     # post['incoming_link_count']

    # --- правки -------------------------------------------------------------
    version = Column(Integer, nullable=True)      # post['version'] (>1 = правился)
    edit_reason = Column(Text, nullable=True)     # post['edit_reason']

    # --- состояние ----------------------------------------------------------
    post_type = Column(SmallInteger, nullable=True)  # post['post_type'] (1=обычный, иначе служебный) — фильтр
    user_deleted = Column(Boolean, nullable=True)    # post['user_deleted']

    __table_args__ = (
        # URL и порядок постов в теме + резолв reply по (topic_id, post_number).
        Index("ix_posts_topic_post_number", "topic_id", "post_number"),
        # Помесячные выборки по юзеру (ядро проекта): author_id + время.
        Index("ix_posts_author_created", "author_id", "created_at"),
    )
