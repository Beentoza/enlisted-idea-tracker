from sqlalchemy import (
    Column, Integer, SmallInteger, BigInteger, Text, Boolean, DateTime, Float,
)
from sqlalchemy.orm import relationship

from database.factory import Base


class User(Base):
    """Пользователь форума. Одна строка = один аккаунт.

    id        — свой внутренний PK (автоинкремент).
    user_id   — форумный id пользователя. UNIQUE + индекс: на него джойнятся
                posts.author_user_id / topics.author_user_id и по нему идёт дедуп.
    username  — ник на форуме.
    account   — булев флаг (напр. живой/активный аккаунт vs мёртвый). Смысл
                уточняется по ходу; пока просто хранится.

    hidden    — профиль скрыт на форуме (настройка «Hide my public profile»).
                Ставится из /u/{username}.json → user['profile_hidden']. Троичное:
                NULL = профиль ещё не проверяли; True = скрыт; False = проверен и
                открыт. Нужно, чтобы отличать реально скрытых от просто добавленных
                юзеров с <30 лайков (у обоих даты/директория пустые, но hidden — нет).

    wrapped_eligible — делаем ли юзеру Wrapped-профиль. Троичное: NULL = отбор ещё
                не гоняли; True/False = вердикт. Критерий за ВСЁ время: >=300 постов
                ИЛИ >=50 созданных тем. С hidden не связано: тот про профиль на
                форуме, этот — про нашу карточку, и на hidden мы не смотрим.

                Это СНИМОК решения, а не правда: критерий выводится из posts/topics
                и после следующего краула с ними разъедется. Так и задумано — LLM-прогон
                Wrapped идёт по замороженному списку кандидатов, и пересчёт «на лету»
                развёл бы готовые профили с тем, что реально прогнали. Проставляется
                отдельным проходом (mark_wrapped), не краулом.

    Профильные поля (roles/group/title/trust/игровые id) — ДИНАМИЧНЫЕ, но
    привязаны к профилю, не к сообщению → живут тут (текущее значение), а не
    копируются в каждый пост. Идут «бесплатно» из пейлоада поста и/или
    /u/{username}.json. Заполняются НЕ клоббер-безопасно: см. add_user (COALESCE),
    чтобы частичный upsert из одного источника не стёр данные из другого.
    """
    __tablename__ = "users"

    id = Column(Integer, primary_key=True)
    user_id = Column(BigInteger, nullable=False, unique=True, index=True)
    username = Column(Text, nullable=True)
    avatar_template = Column(Text, nullable=True)
    created_at = Column(DateTime(timezone=True), nullable=True, index=True)   # регистрация на форуме (user.created_at)
    last_seen_at = Column(DateTime(timezone=True), nullable=True, index=True)  # последний визит (user.last_seen_at)

    # --- роли / профиль (текущее значение, обновляется на крауле) -----------
    hidden = Column(Boolean, nullable=True)             # профиль скрыт: /u/{username}.json → user['profile_hidden']
    moderator = Column(Boolean, nullable=True)          # post['moderator']
    admin = Column(Boolean, nullable=True)              # post['admin']
    staff = Column(Boolean, nullable=True)              # post['staff'] (= mod OR admin)
    primary_group_name = Column(Text, nullable=True)    # post['primary_group_name'] (Helper, Enlisted_Tester…)
    user_title = Column(Text, nullable=True)            # post['user_title']
    trust_level = Column(SmallInteger, nullable=True)   # post['trust_level'] (0..4, динамичный)

    # --- Wrapped ------------------------------------------------------------
    wrapped_eligible = Column(Boolean, nullable=True)   # вердикт отбора, см. докстринг
    # По какому срезу данных вынесен вердикт: без даты снимок не проверить —
    # не видно, гоняли отбор до последнего краула или после.
    wrapped_checked_at = Column(DateTime(timezone=True), nullable=True)
    harsh_share = Column(Float, nullable=True)
    friendly_share = Column(Float, nullable=True)
    harsh_score = Column(SmallInteger, nullable=True)
    friendly_score = Column(SmallInteger, nullable=True)
    mock_dev_share = Column(Float, nullable=True)
    mock_dev_score = Column(SmallInteger, nullable=True)
    topic_count = Column(Integer, nullable=True)
    post_count = Column(Integer, nullable=True)
    likes_per_post = Column(Float, nullable=True)
    topic_score = Column(SmallInteger, nullable=True)
    post_score = Column(SmallInteger, nullable=True)
    like_score = Column(SmallInteger, nullable=True)
    idea_count = Column(Integer, nullable=True)
    idea_uniqueness = Column(Float, nullable=True)
    creativity_score = Column(SmallInteger, nullable=True)

    # --- игровые id (из user_custom_fields) --------------------------------
    gaijin_id = Column(Text, nullable=True, index=True)  # ['gaijin_id'] — durable id, есть у всех, по нему ищем
    pixelstorm_id = Column(Text, nullable=True)          # ['PixelStorm_id'] — есть только у некоторых

    username_lower = Column(Text, nullable=True)
    site_hidden = Column(Boolean, nullable=False, server_default="false") # if users can see certain user

    traits = relationship("PostHostility", back_populates="author")
