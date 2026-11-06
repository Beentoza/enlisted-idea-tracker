from sqlalchemy import select, update, func
from sqlalchemy.dialects.postgresql import insert
from database.models.Users import User
from database.models.Posts import Post
from database.models.Topics import Topic
from helpers.logger import internal_logger as logger

async def get_all_users(session, forum="ru"):
    """Return all users as a list of (user_id, username), for the enrichment
    pass (dates from the profile). Only select; UnitOfWork owns the transaction.
    """
    return (await session.execute(select(User.user_id, User.username).where(User.forum == forum))).all()


async def update_user_dates(session, user_id, created_at=None, last_seen_at=None, hidden=None, forum="ru"):
    await session.execute(
        update(User)
        .where(User.forum == forum, User.user_id == user_id)
        .values(created_at=func.least(created_at, User.created_at,
                                      select(func.min(Post.created_at)).where(Post.author_id==User.id).scalar_subquery()
                                      ), last_seen_at=func.greatest(last_seen_at, User.last_seen_at,
                                                                  select(func.max(Post.created_at)).where(Post.author_id==User.id).scalar_subquery()
                                                                  ), hidden=hidden)
    )


async def add_user(
    session,
    user_id,
    username=None,
    avatar_template=None,
    hidden=None,
    primary_group_name=None,
    pixelstorm_id=None,
    forum="ru",
):
    """Insert or update a user in the given session via PG UPSERT (ON CONFLICT).
    Only execute; commit/rollback belong to UnitOfWork.

    ON CONFLICT (user_id) DO UPDATE: a repeated crawl does not fail on UNIQUE
    but refreshes the fields. A blind insert plus catching IntegrityError does
    not work: the first duplicate error aborts the whole page transaction,
    while UPSERT raises no error.

    Every field in set_ goes through COALESCE(excluded, old): the new value if
    given, otherwise the old one. A user is enriched from different sources:
    enrich_users provides hidden, while the group and pixelstorm_id exist only
    in the post payload (save_posts). Not overwriting with NULL keeps a source
    without a field from erasing what a source with that field wrote. Real
    changes (rename, group change) still go through: a non-NULL excluded wins.
    """
    ins = insert(User).values(
        forum=forum,
        user_id=user_id,
        username=username,
        avatar_template=avatar_template,
        hidden=hidden,
        primary_group_name=primary_group_name,
        pixelstorm_id=pixelstorm_id,
    )
    x = ins.excluded  # values proposed for insertion
    stmt = ins.on_conflict_do_update(
        index_elements=["forum", "user_id"],
        set_={
            "username": func.coalesce(x.username, User.username),
            "avatar_template": func.coalesce(x.avatar_template, User.avatar_template),
            "hidden": func.coalesce(x.hidden, User.hidden),
            "primary_group_name": func.coalesce(x.primary_group_name, User.primary_group_name),
            "pixelstorm_id": func.coalesce(x.pixelstorm_id, User.pixelstorm_id),
        },
    )
    await session.execute(stmt)
    await _link_authors(session, [user_id], forum)
    logger.debug(f"Upserted user {username}")


# Fields enriched from the post payload. hidden is not here: only enrich_users
# sets it, and bulk leaves it alone so it is not nulled when new users are inserted.
_POST_USER_FIELDS = (
    "username", "avatar_template", "primary_group_name", "pixelstorm_id",
)


async def add_users_bulk(session, users_by_id, forum="ru"):
    """Bulk user upsert: one multi-row INSERT ... ON CONFLICT instead of an
    execute per user. Used by the post crawl, where authors are many and
    repeat: distinct users are collected per UoW and written at once.

    users_by_id is {user_id: {field: value, ...}}; every dict has the same set
    of keys (_POST_USER_FIELDS), otherwise multi-row VALUES cannot be built.
    Safe against clobbering (COALESCE), like add_user. hidden is not in set_:
    bulk comes from posts, and hidden is set by enrich_users. Empty input does
    nothing.
    """
    if not users_by_id:
        return
    rows = [
        {"forum": forum, "user_id": uid, **{f: fields.get(f) for f in _POST_USER_FIELDS}}
        for uid, fields in users_by_id.items()
    ]
    ins = insert(User).values(rows)
    x = ins.excluded
    stmt = ins.on_conflict_do_update(
        index_elements=["forum", "user_id"],
        set_={f: func.coalesce(getattr(x, f), getattr(User, f)) for f in _POST_USER_FIELDS},
    )
    await session.execute(stmt)
    await _link_authors(session, list(users_by_id), forum)
    logger.debug(f"Bulk upserted {len(rows)} users")


async def _link_authors(session, user_ids, forum):
    for model in (Topic, Post):
        await session.execute(
            update(model)
            .where(model.forum == forum, User.forum == forum,
                   model.author_user_id == User.user_id,
                   User.user_id.in_(user_ids),
                   model.author_id.is_distinct_from(User.id))
            .values(author_id=User.id)
            .execution_options(synchronize_session=False)
        )
