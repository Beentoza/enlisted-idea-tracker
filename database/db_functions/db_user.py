from sqlalchemy import select, update, func, or_, and_
from sqlalchemy.dialects.postgresql import insert
from database.models.Users import User
from database.models.Posts import Post
from database.models.Topics import Topic
from helpers.logger import internal_logger as logger


def get_all_users(session):
    """Возвращает всех юзеров из базы как список (user_id, username) — для обхода
    при обогащении (даты из профиля). Только select, транзакцией владеет UnitOfWork.
    """
    return session.execute(select(User.user_id, User.username)).all()


def update_user_dates(session, user_id, created_at=None, last_seen_at=None, hidden=None):
    """Проставляет юзеру профильные поля из /u/{username}.json (по форумному
    user_id): даты регистрации/визита + флаг скрытого профиля. Один заход в /u/
    отдаёт всё сразу, поэтому пишем одним UPDATE. Только execute — commit/rollback
    за UnitOfWork.

    hidden троичный: True = профиль скрыт (у такого даты приходят NULL), False =
    проверен и открыт, None = не передан (напр. вызов до внедрения флага). Enrich
    всегда передаёт bool, так что перезатирания NULL'ом на практике нет.
    """
    session.execute(
        update(User)
        .where(User.user_id == user_id)
        .values(created_at=created_at, last_seen_at=last_seen_at, hidden=hidden)
    )


def add_user(
    session,
    user_id,
    username=None,
    avatar_template=None,
    account=None,
    hidden=None,
    moderator=None,
    admin=None,
    staff=None,
    primary_group_name=None,
    user_title=None,
    trust_level=None,
    gaijin_id=None,
    pixelstorm_id=None,
):
    """Кладёт/обновляет юзера в ПЕРЕДАННУЮ сессию через PG UPSERT (ON CONFLICT).
    Только execute — commit/rollback за UnitOfWork (контракт из Kaiji).

    ON CONFLICT (user_id) DO UPDATE: повторный краул НЕ падает на UNIQUE, а
    освежает поля. Слепой insert + перехват IntegrityError НЕ годится — первая же
    дубль-ошибка рвёт всю транзакцию страницы; UPSERT ошибку не бросает.

    ВСЕ поля в set_ через COALESCE(excluded, старое): новое значение, ЕСЛИ
    передано, иначе оставить старое. Юзер обогащается из РАЗНЫХ источников —
    directory_items (users.py) даёт username/avatar/account, а роли/группа/trust/
    игровые id есть ТОЛЬКО в пейлоаде поста (save_posts). Чтобы источник без поля
    не стёр то, что залил источник с полем, — не перезаписываем NULL'ом. Реальные
    изменения (ренейм, смена trust) проходят: excluded не NULL → берётся оно.
    """
    ins = insert(User).values(
        user_id=user_id,
        username=username,
        avatar_template=avatar_template,
        account=account,
        hidden=hidden,
        moderator=moderator,
        admin=admin,
        staff=staff,
        primary_group_name=primary_group_name,
        user_title=user_title,
        trust_level=trust_level,
        gaijin_id=gaijin_id,
        pixelstorm_id=pixelstorm_id,
    )
    x = ins.excluded  # значения, предложенные к вставке
    stmt = ins.on_conflict_do_update(
        index_elements=["user_id"],
        set_={
            "username": func.coalesce(x.username, User.username),
            "avatar_template": func.coalesce(x.avatar_template, User.avatar_template),
            "account": func.coalesce(x.account, User.account),
            "hidden": func.coalesce(x.hidden, User.hidden),
            "moderator": func.coalesce(x.moderator, User.moderator),
            "admin": func.coalesce(x.admin, User.admin),
            "staff": func.coalesce(x.staff, User.staff),
            "primary_group_name": func.coalesce(x.primary_group_name, User.primary_group_name),
            "user_title": func.coalesce(x.user_title, User.user_title),
            "trust_level": func.coalesce(x.trust_level, User.trust_level),
            "gaijin_id": func.coalesce(x.gaijin_id, User.gaijin_id),
            "pixelstorm_id": func.coalesce(x.pixelstorm_id, User.pixelstorm_id),
        },
    )
    session.execute(stmt)
    logger.debug(f"Upserted user {username}")


# поля, которые обогащаются ИЗ ПЕЙЛОАДА ПОСТА (account тут нет — его ставит
# только user-краул; в bulk не трогаем, чтобы не занулить на insert новых).
_POST_USER_FIELDS = (
    "username", "avatar_template", "moderator", "admin", "staff",
    "primary_group_name", "user_title", "trust_level", "gaijin_id", "pixelstorm_id",
)


def add_users_bulk(session, users_by_id):
    """Пачечный апсерт юзеров: ОДИН multi-row INSERT ... ON CONFLICT вместо
    execute на каждого. Для крауля постов, где авторов много и они повторяются —
    копим distinct по UoW и заливаем разом.

    users_by_id — {user_id: {поле: значение, ...}}; в каждом словаре ОДИН и тот же
    набор ключей (_POST_USER_FIELDS), иначе multi-row VALUES не соберётся. Клоббер-
    безопасно (COALESCE), как add_user. account в set_ не входит — bulk идёт из
    постов, а account — забота user-краула. Пусто → ничего.
    """
    if not users_by_id:
        return
    rows = [
        {"user_id": uid, **{f: fields.get(f) for f in _POST_USER_FIELDS}}
        for uid, fields in users_by_id.items()
    ]
    ins = insert(User).values(rows)
    x = ins.excluded
    stmt = ins.on_conflict_do_update(
        index_elements=["user_id"],
        set_={f: func.coalesce(getattr(x, f), getattr(User, f)) for f in _POST_USER_FIELDS},
    )
    session.execute(stmt)
    logger.debug(f"Bulk upserted {len(rows)} users")


# --- отбор кандидатов на Wrapped-профиль -----------------------------------

WRAPPED_MIN_POSTS = 300    # постов за всё время
WRAPPED_MIN_TOPICS = 50    # ИЛИ созданных тем за всё время


def _wrapped_counts():
    """Два CTE со счётчиками на автора: посты и созданные темы.

    Считаем по ВНУТРЕННЕМУ author_id — тому, что проставляет resolve.py. Отсюда
    жёсткий порядок: отбор гонять ПОСЛЕ резолва, иначе author_id везде NULL,
    счётчики выйдут нулевыми и снимок станет «False всем» — молча, без ошибки.

    Фильтр постов фиксируем тут, чтобы «300 постов» не значило разное в разные
    дни: post_type == 1 (служебные посты не в счёт) и не удалённые автором.
    coalesce(user_deleted, false) — краул до внедрения флага оставлял NULL, а
    NULL != false отбросил бы старые посты.
    """
    posts = (
        select(Post.author_id.label("author_id"), func.count().label("n"))
        .where(Post.author_id.isnot(None))
        .where(Post.post_type == 1)
        .where(func.coalesce(Post.user_deleted, False).is_(False))
        .group_by(Post.author_id)
        .cte("wrapped_posts")
    )
    topics = (
        select(Topic.author_id.label("author_id"), func.count().label("n"))
        .where(Topic.author_id.isnot(None))
        .group_by(Topic.author_id)
        .cte("wrapped_topics")
    )
    return posts, topics


def _wrapped_expr(posts_cte, topics_cte, min_posts, min_topics):
    """(n_постов, n_тем, прошёл-ли) как выражения, скоррелированные с users.id.

    Скалярные подзапросы к CTE, а не UPDATE ... FROM: users — цель апдейта, её
    нельзя ещё раз положить в FROM и LEFT JOIN'ом дотянуть до авторов без постов.
    А они нужны: у них счётчик 0 → coalesce → честный False.
    """
    n_posts = func.coalesce(
        select(posts_cte.c.n).where(posts_cte.c.author_id == User.id).scalar_subquery(), 0
    )
    n_topics = func.coalesce(
        select(topics_cte.c.n).where(topics_cte.c.author_id == User.id).scalar_subquery(), 0
    )
    eligible = or_(n_posts >= min_posts, n_topics >= min_topics)
    return n_posts, n_topics, eligible


def mark_wrapped_eligible(session, min_posts=WRAPPED_MIN_POSTS, min_topics=WRAPPED_MIN_TOPICS):
    """Проставляет вердикт отбора на Wrapped-профиль ВСЕМ юзерам. Один UPDATE.

    Критерий: >=min_posts постов ИЛИ >=min_topics созданных тем за всё время.

    НЕ идемпотентный guard'ом, как resolve_* (те трогают только свои NULL) —
    наоборот, перезаписывает ВЕСЬ снимок целиком, включая уже проставленные
    строки. Так и надо: снимок должен быть согласован сам с собой и с одной
    датой, а не слоями от разных прогонов.

    Пишем True/False всем, а не только прошедшим: иначе непрошедшие остались бы
    NULL и «не прошёл» стало бы неотличимо от «не считали».

    wrapped_checked_at ставится тем же UPDATE (func.now() = время начала
    транзакции), чтобы снимок и его дата не разъехались.

    Возвращает число затронутых строк (= всех юзеров). Разбивку по веткам см.
    wrapped_breakdown.
    """
    posts, topics = _wrapped_counts()
    _, _, eligible = _wrapped_expr(posts, topics, min_posts, min_topics)
    stmt = update(User).values(
        wrapped_eligible=eligible,
        wrapped_checked_at=func.now(),
    )
    result = session.execute(stmt)
    logger.info(
        f"mark_wrapped_eligible: вердикт проставлен {result.rowcount} юзерам "
        f"(порог: {min_posts} постов ИЛИ {min_topics} тем)"
    )
    return result.rowcount


def wrapped_breakdown(session, min_posts=WRAPPED_MIN_POSTS, min_topics=WRAPPED_MIN_TOPICS):
    """Разбивка отбора по веткам: (всего_прошло, по_постам, только_по_темам).

    Нужна, чтобы видеть, что реально добавляет ветка с темами. Если only_topics
    ноль — критерий на деле «{min_posts} постов», а OR декоративный.

    Отдельный проход по posts/topics (ещё раз агрегирует), но это разовый прогон —
    дешевле, чем гадать. Только select.
    """
    posts, topics = _wrapped_counts()
    n_posts, n_topics, eligible = _wrapped_expr(posts, topics, min_posts, min_topics)
    row = session.execute(
        select(
            func.count().filter(eligible),
            func.count().filter(n_posts >= min_posts),
            func.count().filter(and_(n_topics >= min_topics, n_posts < min_posts)),
        ).select_from(User)
    ).one()
    logger.info(
        f"wrapped_breakdown: прошло {row[0]} (по постам {row[1]}, только по темам {row[2]})"
    )
    return tuple(row)
