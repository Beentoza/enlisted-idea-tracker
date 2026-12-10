from __future__ import annotations

import random
import uuid
from datetime import date, datetime
from types import SimpleNamespace
from typing import TYPE_CHECKING, Any, Sequence

from sqlalchemy import Date, Float, Row, Select, and_, cast, delete, distinct, func, literal, null, or_, select, tuple_, union_all, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from database.models import (
    AuthorMonth,
    AuthorPart,
    PageView,
    PairVote,
    PatchBlock,
    PatchNote,
    Post,
    SiteSettings,
    Suggestion,
    SuggestionCandidate,
    SuggestionPatchnote,
    Topic,
    Update,
    User,
    user_month_stats,
)
if TYPE_CHECKING:
    from idea_filters import IdeaFilters
from player_filters import PlayerFilters, PlayerSort
from services.cache import catalog_cache

MONTH_UTC = func.date_trunc("month", Post.created_at.op("AT TIME ZONE")("UTC"))
TOPIC_MONTH_UTC = func.date_trunc("month", Topic.created_at.op("AT TIME ZONE")("UTC"))
NEWS_CATEGORY_IDS = {"ru": 11, "en": 7}

# Forum privacy blocks profiles; site moderation also blocks public attribution.
# NULL means the forum privacy flag has not been collected; only True hides.
PUBLIC_IDEA_AUTHOR = User.site_hidden.is_(False)
PUBLIC_USER = and_(User.site_hidden.is_(False), User.hidden.is_not(True))


def _has_suggestions(forum):
    return (
        select(1)
        .select_from(Topic)
        .join(Suggestion, Suggestion.topic_id == Topic.id)
        .join(SuggestionPatchnote, SuggestionPatchnote.suggestion_id == Suggestion.id)
        .where(Topic.author_id == User.id, Topic.forum == forum,
               SuggestionPatchnote.relation.in_(("done", "near")))
        .correlate(User)
        .exists()
    )


# A profile needs at least one matched idea from the user's own Russian-forum
# topic. Correlate only User: callers may also join Topic and Suggestion outside.
HAS_SUGGESTIONS = _has_suggestions("ru")


async def get_latest_processed_suggestion_date(session: AsyncSession, forum="ru") -> datetime | None:
    stmt = select(func.max(Topic.created_at)).where(
        Topic.forum == forum,
        Topic.cut_status.is_(True),
    )
    return (await session.execute(stmt)).scalar_one()


async def search_users(session: AsyncSession, query: str, limit: int = 10, forum="ru") -> list[str]:
    """Search users by a substring of their nickname, case-insensitive.

    Relies on the DB's C.UTF-8 ctype: under the plain "C" locale Postgres's lower()
    folds only ASCII and Cyrillic nicknames typed in another case would not match.
    """
    stmt = (
        select(User.username)
        .where(
            func.lower(User.username).like(f"%{query.lower()}%"),
            User.forum == forum,
            _has_suggestions(forum),
            PUBLIC_USER,
        )
        .order_by(User.username)
        .limit(limit)
    )
    result = await session.execute(stmt)
    return list(result.scalars().all())


async def get_user_by_username(session: AsyncSession, username: str, forum="ru") -> User | None:
    """Case-insensitive like search_users(), see its docstring.

    Applies the same filters as search_users(): only authors with matched ideas have a profile,
    and forum-hidden or site-hidden users 404 like a nonexistent account instead of leaking
    that it exists but was hidden.
    """
    stmt = select(User).where(
        func.lower(User.username) == username.lower(),
        User.forum == forum,
        _has_suggestions(forum),
        PUBLIC_USER,
    )
    result = await session.execute(stmt)
    return result.scalar_one_or_none()


async def get_users_page(
    session: AsyncSession, offset: int, limit: int, query: str | None = None
) -> tuple[list[User], int]:
    """Case-insensitive like search_users(), see its docstring."""
    conditions = [User.forum == "ru", HAS_SUGGESTIONS]
    if query:
        conditions.append(func.lower(User.username).like(f"%{query.lower()}%"))

    count_stmt = select(func.count()).select_from(User).where(*conditions)
    total = (await session.execute(count_stmt)).scalar_one()

    stmt = (
        select(User)
        .where(*conditions)
        .order_by(User.username)
        .offset(offset)
        .limit(limit)
    )
    result = await session.execute(stmt)
    return list(result.scalars().all()), total


async def set_user_hidden(session: AsyncSession, username: str, hidden: bool) -> User | None:
    """Change user's status to hidden or conversely"""
    stmt = (
        update(User)
        .where(User.forum == "ru", func.lower(User.username) == username.lower())
        .values(site_hidden=hidden)
        .returning(User)
    )
    result = await session.execute(stmt)
    return result.scalar_one_or_none()


async def get_site_settings(session: AsyncSession) -> SiteSettings:
    stmt = select(SiteSettings).where(SiteSettings.id == 1)
    result = await session.execute(stmt)
    return result.scalar_one()


async def update_site_settings(session: AsyncSession, fields: dict) -> SiteSettings:
    """Update given site settings fields and return the row"""
    if fields:
        stmt = update(SiteSettings).where(SiteSettings.id == 1).values(**fields)
        await session.execute(stmt)
    return await get_site_settings(session)


async def get_forum_monthly_activity(session: AsyncSession, forum="ru") -> Sequence[Row[tuple]]:
    """Count total forum posts grouped by month"""
    stmt = (
        select(MONTH_UTC.label("month"), func.count())
        .where(Post.forum == forum)
        .group_by(MONTH_UTC)
        .order_by(MONTH_UTC)
    )
    result = await session.execute(stmt)
    return result.all()


async def _count_users_by_month(session: AsyncSession, date_column, forum) -> Sequence[Row[tuple]]:
    """Count users grouped by the month of the given User date column, skipping users without a date"""
    month = func.date_trunc("month", date_column.op("AT TIME ZONE")("UTC"))
    stmt = (
        select(month.label("month"), func.count().label("users"))
        .where(User.forum == forum, date_column.is_not(None))
        .group_by(month)
        .order_by(month)
    )
    result = await session.execute(stmt)
    return result.all()


async def get_forum_monthly_inflow(session: AsyncSession, forum="ru") -> Sequence[Row[tuple]]:
    """Users who registered in month N (User.created_at)"""
    return await _count_users_by_month(session, User.created_at, forum)


async def get_forum_monthly_outflow(session: AsyncSession, forum="ru") -> Sequence[Row[tuple]]:
    """Users whose last visit was in month N (User.last_seen_at), i.e. who left"""
    return await _count_users_by_month(session, User.last_seen_at, forum)


async def get_forum_monthly_topic_stats(session: AsyncSession, forum="ru") -> Sequence[
    Row[tuple]]:
    stmt = (
        select(
            TOPIC_MONTH_UTC.label("month"),
            func.coalesce(func.sum(Topic.like_count), 0).label("likes"),
            func.coalesce(func.sum(Topic.views), 0).label("views"),
            func.avg(Topic.posts_count).label("avg_posts"),
            func.count().label("topics"),
            func.count().filter(Topic.category_id == NEWS_CATEGORY_IDS[forum]).label("news"),
        )
        .where(Topic.forum == forum)
        .group_by(TOPIC_MONTH_UTC)
        .order_by(TOPIC_MONTH_UTC)
    )
    result = await session.execute(stmt)
    return result.all()


async def get_forum_monthly_implemented(session: AsyncSession, lang="ru") -> Sequence[Row[tuple]]:
    """Ideas implemented per month, dated by the update that first implemented them.

    Same criterion as IMPLEMENTED: relation 'done' and scope 'вровень'. An idea often matches
    several patch notes, so each one is counted once, in the month of its earliest update.
    The update date is used rather than the topic date: an idea waits ~9 months for its patch
    (median), so by topic date the recent years would look empty only because they're not caught up yet.
    """
    first_patch = (
        select(SuggestionPatchnote.suggestion_id, func.min(Update.published_at).label("published_at"))
        .join(PatchNote, PatchNote.id == SuggestionPatchnote.patchnote_id)
        .join(Update, Update.id == PatchNote.update_id)
        .join(Suggestion, Suggestion.id == SuggestionPatchnote.suggestion_id)
        .join(Topic, Topic.id == Suggestion.topic_id)
        .where(*IMPLEMENTED, Update.lang == lang, Topic.forum == lang)
        .group_by(SuggestionPatchnote.suggestion_id)
        .subquery()
    )
    month = func.date_trunc("month", first_patch.c.published_at)
    stmt = select(month.label("month"), func.count().label("ideas")).group_by(month).order_by(month)
    result = await session.execute(stmt)
    return result.all()


async def get_achievement_counts(session: AsyncSession, lang="ru") -> Row[tuple]:
    """Totals for the "Сводка" dashboard, fetched in one round trip via scalar subqueries.

    Players and their posts come from author_month (6 ms) rather than counting post_tag rows
    (0.7 s): it holds exactly the analyzed authors and their post counts, already summed per month.
    Suggestions are the topics the ideas were cut from; updates only count news that have patch notes,
    the rest are events and sales.
    """
    stmt = select(
        select(func.count(func.distinct(AuthorMonth.author_id)))
        .join(User, User.id == AuthorMonth.author_id).where(User.forum == lang).scalar_subquery().label("players"),
        select(func.sum(AuthorMonth.post_count))
        .join(User, User.id == AuthorMonth.author_id).where(User.forum == lang).scalar_subquery().label("posts"),
        select(func.count(func.distinct(Suggestion.topic_id)))
        .join(Topic, Topic.id == Suggestion.topic_id).where(Topic.forum == lang).scalar_subquery().label("suggestions"),
        select(func.count()).select_from(Suggestion)
        .join(Topic, Topic.id == Suggestion.topic_id).where(Topic.forum == lang).scalar_subquery().label("ideas"),
        select(func.count(func.distinct(PatchNote.update_id)))
        .join(Update, Update.id == PatchNote.update_id).where(Update.lang == lang).scalar_subquery().label("updates"),
        select(func.count()).select_from(PatchNote)
        .join(Update, Update.id == PatchNote.update_id).where(Update.lang == lang).scalar_subquery().label("patchnotes"),
        select(func.count(func.distinct(SuggestionPatchnote.patchnote_id)))
        .join(PatchNote, PatchNote.id == SuggestionPatchnote.patchnote_id)
        .join(Update, Update.id == PatchNote.update_id)
        .join(Suggestion, Suggestion.id == SuggestionPatchnote.suggestion_id)
        .join(Topic, Topic.id == Suggestion.topic_id)
        .where(*IMPLEMENTED, Update.lang == lang, Topic.forum == lang)
        .scalar_subquery()
        .label("patchnotes_done"),
    )
    result = await session.execute(stmt)
    return result.one()


async def get_tone_counts(session: AsyncSession) -> list[tuple[str, int]]:
    """How many analyzed posts got each tone, most common first"""
    stmt = (
        select(Post.tag, func.count())
        .where(Post.forum == "ru", Post.tag.isnot(None))
        .group_by(Post.tag)
        .order_by(func.count().desc())
    )
    result = await session.execute(stmt)
    return [(tag, count) for tag, count in result.all()]


async def get_monthly_activity(
    session: AsyncSession, user_id: int, forum="ru"
) -> Sequence[AuthorMonth | Row[tuple]]:
    if forum == "en":
        month = cast(MONTH_UTC, Date)
        stmt = (
            select(month.label("year_month"), func.count().label("post_count"))
            .where(Post.author_id == user_id, Post.forum == forum)
            .group_by(month)
            .order_by(month)
        )
        return (await session.execute(stmt)).all()

    stmt = (
        select(AuthorMonth)
        .where(AuthorMonth.author_id == user_id)
        .order_by(AuthorMonth.year_month)
    )
    result = await session.execute(stmt)
    return list(result.scalars().all())


async def get_theme_records(session: AsyncSession, user_id: int) -> list[dict]:
    stmt = (
        select(AuthorMonth.year_month, AuthorPart.id, AuthorPart.summary, AuthorPart.themes)
        .join(AuthorPart, AuthorPart.author_month_id == AuthorMonth.id)
        .where(AuthorMonth.author_id == user_id)
        .order_by(AuthorMonth.year_month, AuthorPart.part_no)
    )
    result = await session.execute(stmt)
    rows = result.all()

    part_ids = [part_id for _, part_id, _, _ in rows]
    count_stmt = (
        select(Post.part_id, Post.theme, func.count())
        .where(Post.part_id.in_(part_ids), Post.fit.in_(["core", "related"]))
        .group_by(Post.part_id, Post.theme)
    )
    count_result = await session.execute(count_stmt)
    counts = {(part_id, theme): count for part_id, theme, count in count_result.all()}

    months: dict[str, list[dict]] = {}
    for year_month, part_id, summary, themes in rows:
        month_key = year_month.strftime("%Y-%m")

        theme_list = []
        for theme in themes or []:
            name = (theme.get("name") or "").strip()
            if not name:
                continue
            count = counts.get((part_id, theme.get("id")), 0)
            theme_list.append(
                {"part_id": part_id, "id": theme.get("id"), "text": name, "count": count}
            )

        summary_text = (summary or "").strip()
        if not summary_text and not theme_list:
            continue

        months.setdefault(month_key, []).append(
            {"summary": summary_text, "themes": theme_list}
        )

    return [
        {"month": month, "parts": parts}
        for month, parts in months.items()
    ]


async def get_theme_messages(session: AsyncSession, user_id: int, part_id: int, theme_id: int) -> list[dict]:
    """Messages of one theme, limited to the given author so a part_id can't be used to read someone else's"""
    stmt = (
        select(Post.text_clean, Topic.topic_id, Post.post_number)
        .join(Topic, Topic.id == Post.topic_id)
        .join(User, User.id == Post.author_id)
        .where(
            User.id == user_id,
            Post.part_id == part_id,
            Post.theme == theme_id,
            Post.fit.in_(["core", "related"]),
        )
        .order_by(Post.created_at, Post.forum_post_id)
    )
    result = await session.execute(stmt)
    return [
        {"text": text, "topic_id": topic_id, "post_number": post_number}
        for text, topic_id, post_number in result.all()
        if text
    ]


async def get_implemented_idea_rows(session: AsyncSession, user_id: int, forum="ru") -> Sequence[Row[tuple]]:
    """
    Flat rows for the user's topics: one row per (idea, patch note line) the judge marked 'done' or
    'near', any scope, with Qwen's ce_score of the pair (None if it has no candidate row).
    Unfiltered on purpose: the profile caches these per player and every visitor's checkboxes
    and score threshold pick from them (services.architect.verdict_bucket)
    """
    stmt = (
        select(
            Topic.topic_id,
            Topic.id.label("topic_pk"),
            Topic.forum,
            Topic.title.label("topic_title"),
            Topic.created_at.label("topic_created_at"),
            Suggestion.id.label("suggestion_id"),
            Suggestion.num.label("suggestion_num"),
            Suggestion.suggestion,
            Update.news_id,
            Update.lang.label("news_lang"),
            PatchNote.id.label("patchnote_id"),
            PatchNote.num.label("patchnote_num"),
            PatchNote.patchnote,
            Update.title.label("news_title"),
            cast(Update.published_at, Date).label("published_at"),
            SuggestionPatchnote.relation,
            SuggestionPatchnote.scope,
            SuggestionCandidate.ce_score,
        )
        .join(Suggestion, Suggestion.topic_id == Topic.id)
        .join(SuggestionPatchnote, SuggestionPatchnote.suggestion_id == Suggestion.id)
        .join(PatchNote, PatchNote.id == SuggestionPatchnote.patchnote_id)
        .join(Update, Update.id == PatchNote.update_id)
        .join(User, User.id == Topic.author_id)
        # both keys: the candidate table has a row per (idea, line), joined by the idea alone
        # every judged line would repeat once per candidate of that idea
        .outerjoin(SuggestionCandidate, and_(
            SuggestionCandidate.suggestion_id == SuggestionPatchnote.suggestion_id,
            SuggestionCandidate.patchnote_id == SuggestionPatchnote.patchnote_id,
        ))
        .where(User.id == user_id, Topic.forum == forum, Update.lang == forum,
               SuggestionPatchnote.relation.in_(("done", "near")))
    )
    result = await session.execute(stmt)
    return result.all()


async def count_topic_suggestions(session: AsyncSession, topic_ids: list[int]) -> dict[int, int]:
    """Number of ideas extracted from each topic, judged or not ({topic_id: count})"""
    if not topic_ids:
        return {}
    stmt = (
        select(Suggestion.topic_id, func.count())
        .where(Suggestion.topic_id.in_(topic_ids))
        .group_by(Suggestion.topic_id)
    )
    result = await session.execute(stmt)
    return dict(result.all())


IMPLEMENTED = (SuggestionPatchnote.relation == "done", SuggestionPatchnote.scope == "вровень")


def _icu_lower(column):
    """lower() that folds Cyrillic too: the "C" locale's plain lower() is ASCII-only (see search_users)"""
    return func.lower(column.collate("und-x-icu"))


def _news_pair_conditions(filters: IdeaFilters | None):
    if filters is None:
        return IMPLEMENTED
    relation = SuggestionPatchnote.relation
    scope = SuggestionPatchnote.scope
    buckets = [and_(relation == "done", scope == "вровень")]
    if "part" in filters.show:
        buckets.append(and_(relation == "done", scope != "вровень"))
    if "wide" in filters.show:
        buckets.append(and_(relation == "near", scope == "правка_общая_просьба_частная"))
    if "near" in filters.show:
        buckets.append(and_(relation == "near", scope != "правка_общая_просьба_частная"))
    candidate = select(1).where(
        SuggestionCandidate.suggestion_id == SuggestionPatchnote.suggestion_id,
        SuggestionCandidate.patchnote_id == SuggestionPatchnote.patchnote_id,
        SuggestionCandidate.ce_score >= filters.min_score,
    ).correlate(SuggestionPatchnote).exists()
    return (or_(*buckets), candidate)


def _patchnote_authors(filters: IdeaFilters | None, forum: str, patchnote_ids: Select):
    """
    (patchnote_id, authors) for every patch note line with implemented ideas: how many players
    asked for it, i.e. distinct topic authors, site-hidden users left out. Lines without ideas are absent.
    """
    return (
        select(SuggestionPatchnote.patchnote_id, func.count(distinct(Topic.author_id)).label("authors"))
        .join(Suggestion, Suggestion.id == SuggestionPatchnote.suggestion_id)
        .join(Topic, Topic.id == Suggestion.topic_id)
        .join(User, User.id == Topic.author_id)
        .where(SuggestionPatchnote.patchnote_id.in_(patchnote_ids))
        .where(*_news_pair_conditions(filters), Topic.forum == forum, User.forum == forum, PUBLIC_IDEA_AUTHOR)
        .group_by(SuggestionPatchnote.patchnote_id)
        .subquery()
    )


async def search_patchnotes_page(
    session: AsyncSession, query: str, kind: str | None, offset: int, limit: int, lang="ru"
) -> tuple[Sequence[Row[tuple]], int]:
    """Literal substring search over individual changes, independent of idea matches."""
    stmt = select(
        PatchNote.id.label("patchnote_id"), PatchNote.patchnote, PatchNote.type,
        Update.news_id, Update.lang, Update.title, Update.published_at,
    ).join(Update, Update.id == PatchNote.update_id).where(Update.lang == lang)
    query = query.strip()
    if query:
        stmt = stmt.where(_icu_lower(PatchNote.patchnote).contains(query.lower(), autoescape=True))
    if kind:
        stmt = stmt.where(PatchNote.type == kind)
    total = (await session.execute(select(func.count()).select_from(stmt.subquery()))).scalar_one()
    result = await session.execute(
        stmt.order_by(Update.published_at.desc(), Update.news_id.desc(), PatchNote.num, PatchNote.id)
        .offset(offset).limit(limit)
    )
    return result.all(), total


async def get_updates_page(
    session: AsyncSession, query: str | None, offset: int, limit: int, lang="ru"
) -> tuple[Sequence[Row[tuple]], int]:
    """
    One page of updates that were cut into patch notes, newest first, and the total count; query matches the title.
    Each row also has how many patch note lines the update has and how many of them match players' ideas,
    the same rule that colours the lines on the news page (_patchnote_authors).
    """
    eligible = select(Update.id).where(
        Update.lang == lang,
        select(1).where(PatchNote.update_id == Update.id).exists(),
    )
    if query:
        eligible = eligible.where(_icu_lower(Update.title).contains(query.lower(), autoescape=True))
    total = (await session.execute(select(func.count()).select_from(eligible.subquery()))).scalar_one()
    if offset >= total:
        return [], total

    page = eligible.order_by(Update.published_at.desc(), Update.news_id.desc()).offset(offset).limit(limit).cte()
    page_patchnotes = select(PatchNote.id).join(page, page.c.id == PatchNote.update_id)
    authors = _patchnote_authors(None, lang, page_patchnotes)
    counts = (
        select(
            PatchNote.update_id,
            func.count(PatchNote.id).label("patchnotes"),
            # count(column) skips NULLs: lines without ideas didn't join a row
            func.count(authors.c.patchnote_id).label("with_ideas"),
        )
        .join(page, page.c.id == PatchNote.update_id)
        .outerjoin(authors, authors.c.patchnote_id == PatchNote.id)
        .group_by(PatchNote.update_id)
        .subquery()
    )
    # inner join: an update that wasn't cut into patch notes has no counts row and drops out
    stmt = select(
        Update.news_id,
        Update.lang,
        Update.title,
        cast(Update.published_at, Date).label("published_at"),
        counts.c.patchnotes,
        counts.c.with_ideas,
    ).join(counts, counts.c.update_id == Update.id).order_by(Update.published_at.desc(), Update.news_id.desc())
    result = await session.execute(stmt)
    return result.all(), total


async def get_home_stories(session: AsyncSession, forum="ru") -> dict:
    """Latest update plus at most two strict matches, without a visibility cache."""
    updates = select(Update.id, Update.news_id, Update.title, Update.published_at).where(
        Update.lang == forum,
    ).order_by(Update.published_at.desc(), Update.news_id.desc()).limit(1)
    latest = (await session.execute(updates.where(select(1).where(PatchNote.update_id == Update.id).exists()))).first()
    if latest is None:
        return {"latest": None, "source": None, "stories": []}

    pairs = (
        select(
            PatchNote.update_id, PatchNote.id.label("patchnote_id"), PatchNote.patchnote,
            PatchNote.num, Suggestion.suggestion, User.username,
            Topic.topic_id, Topic.forum, Topic.title.label("topic_title"),
            Topic.created_at, SuggestionCandidate.ce_score,
            func.row_number().over(
                partition_by=PatchNote.id,
                order_by=(SuggestionCandidate.ce_score.desc(), Topic.created_at, Suggestion.id),
            ).label("position"),
        )
        .select_from(PatchNote)
        .join(SuggestionPatchnote, SuggestionPatchnote.patchnote_id == PatchNote.id)
        .join(Suggestion, Suggestion.id == SuggestionPatchnote.suggestion_id)
        .join(Topic, Topic.id == Suggestion.topic_id)
        .join(User, User.id == Topic.author_id)
        .join(SuggestionCandidate, and_(
            SuggestionCandidate.suggestion_id == Suggestion.id,
            SuggestionCandidate.patchnote_id == PatchNote.id,
        ))
        .where(Topic.forum == forum, User.forum == forum, PUBLIC_IDEA_AUTHOR, SuggestionPatchnote.relation == "done",
               SuggestionPatchnote.scope == "вровень", SuggestionCandidate.ce_score >= 3,
               func.trim(PatchNote.proof) != "")
    )
    # Keep the lookup correlated so Postgres can stop at the first qualifying
    # patch note for each update instead of aggregating matches across the forum.
    eligible = pairs.with_only_columns(1).where(PatchNote.update_id == Update.id).correlate(Update).offset(0)
    source = (await session.execute(updates.where(eligible.exists()))).first()
    if source is None:
        return {"latest": latest, "source": None, "stories": []}
    # Restrict the window to one update; choose different patch notes, one author each.
    ranked = pairs.where(PatchNote.update_id == source.id).subquery()
    stories = (await session.execute(select(ranked).where(ranked.c.position == 1)
        .order_by(ranked.c.ce_score.desc(), ranked.c.num, ranked.c.patchnote_id).limit(2))).all()
    return {"latest": latest, "source": source, "stories": stories}


async def get_update(session: AsyncSession, news_id: int, lang="ru") -> Update | None:
    return (await session.execute(select(Update).where(Update.news_id == news_id, Update.lang == lang))).scalar_one_or_none()


async def get_news_blocks(session: AsyncSession, update_id: int) -> list[PatchBlock]:
    """Text lines, images and tables of a news item as the LLM split it, in reading order"""
    stmt = select(PatchBlock).where(PatchBlock.update_id == update_id).order_by(PatchBlock.id)
    result = await session.execute(stmt)
    return list(result.scalars().all())


async def get_news_patchnotes(
    session: AsyncSession, update_id: int, filters: IdeaFilters | None = None, forum="ru"
) -> Sequence[Row[tuple]]:
    """Patch note lines of a news item, each with how many players asked for it (0 if nobody)"""
    authors = _patchnote_authors(filters, forum, select(PatchNote.id).where(PatchNote.update_id == update_id))
    stmt = (
        select(
            PatchNote.id,
            PatchNote.num,
            PatchNote.source,
            PatchNote.source_id,
            PatchNote.proof,
            PatchNote.patchnote,
            func.coalesce(authors.c.authors, 0).label("authors"),
        )
        .outerjoin(authors, authors.c.patchnote_id == PatchNote.id)
        .where(PatchNote.update_id == update_id)
        .order_by(PatchNote.num)
    )
    result = await session.execute(stmt)
    return result.all()



async def get_news_idea_authors(
    session: AsyncSession, update_id: int, filters: IdeaFilters | None = None, forum="ru"
) -> Sequence[Row[tuple]]:
    """
    (patchnote_id, username, avatar_template, has_profile): every player whose implemented idea
    matches a line of this news, one row per (line, player). Site-hidden players are left out, the same
    rule _patchnote_authors uses to colour the lines, so the column and the colours agree.
    """
    stmt = (
        select(
            SuggestionPatchnote.patchnote_id,
            User.username,
            User.avatar_template,
            and_(_has_suggestions(forum), PUBLIC_USER).label("has_profile"),
        )
        .join(PatchNote, PatchNote.id == SuggestionPatchnote.patchnote_id)
        .join(Suggestion, Suggestion.id == SuggestionPatchnote.suggestion_id)
        .join(Topic, Topic.id == Suggestion.topic_id)
        .join(User, User.id == Topic.author_id)
        .where(PatchNote.update_id == update_id, Topic.forum == forum, User.forum == forum,
               *_news_pair_conditions(filters), PUBLIC_IDEA_AUTHOR)
        .distinct()
    )
    result = await session.execute(stmt)
    return result.all()

async def get_patchnote_idea_rows(
    session: AsyncSession, patchnote_id: int, filters: IdeaFilters | None = None,
    *, suggestion_id: int | None = None, forum="ru", check_update_language=False,
) -> Sequence[Row[tuple]]:
    """Matched ideas; an explicit shared pair bypasses display filters, never moderation."""
    conditions = _news_pair_conditions(filters) if suggestion_id is None else (
        SuggestionPatchnote.suggestion_id == suggestion_id,
        SuggestionPatchnote.relation.in_(("done", "near")),
    )
    stmt = (
        select(
            User.id.label("author_id"),
            User.username,
            and_(_has_suggestions(forum), PUBLIC_USER).label("has_profile"),
            Topic.topic_id,
            Topic.id.label("topic_pk"),
            Topic.forum,
            Topic.title.label("topic_title"),
            Topic.created_at.label("topic_created_at"),
            # the opening post's likes, i.e. support for the suggestion itself: Topic.like_count also
            # counts likes on every reply, so a heated argument would outrank a well-liked idea
            Post.like_count,
            Topic.views,
            Suggestion.id.label("suggestion_id"),
            Suggestion.num.label("suggestion_num"),
            Suggestion.suggestion,
            SuggestionPatchnote.relation,
            SuggestionPatchnote.scope,
            SuggestionCandidate.ce_score,
        )
        .select_from(SuggestionPatchnote)
        .join(Suggestion, Suggestion.id == SuggestionPatchnote.suggestion_id)
        .join(Topic, Topic.id == Suggestion.topic_id)
        .join(Post, (Post.topic_id == Topic.id) & (Post.post_number == 1))
        .join(User, User.id == Topic.author_id)
        .outerjoin(SuggestionCandidate, and_(
            SuggestionCandidate.suggestion_id == SuggestionPatchnote.suggestion_id,
            SuggestionCandidate.patchnote_id == SuggestionPatchnote.patchnote_id,
        ))
        .where(SuggestionPatchnote.patchnote_id == patchnote_id, Topic.forum == forum, User.forum == forum,
               *conditions, PUBLIC_IDEA_AUTHOR)
    )
    if check_update_language:
        stmt = stmt.join(PatchNote, PatchNote.id == SuggestionPatchnote.patchnote_id).join(
            Update, Update.id == PatchNote.update_id
        ).where(Update.lang == forum)
    result = await session.execute(stmt)
    return result.all()



Pair = tuple[int, int]  # (suggestion_id, patchnote_id)


async def pair_exists(session: AsyncSession, suggestion_id: int, patchnote_id: int, forum="ru") -> bool:
    """Whether the judge matched this idea with this line at all, so votes can't be cast on made-up pairs"""
    stmt = (
        select(SuggestionPatchnote.id)
        .join(Suggestion, Suggestion.id == SuggestionPatchnote.suggestion_id)
        .join(Topic, Topic.id == Suggestion.topic_id)
        .join(PatchNote, PatchNote.id == SuggestionPatchnote.patchnote_id)
        .join(Update, Update.id == PatchNote.update_id)
        .where(SuggestionPatchnote.suggestion_id == suggestion_id, SuggestionPatchnote.patchnote_id == patchnote_id,
               Topic.forum == forum, Update.lang == forum)
    )
    return (await session.execute(stmt.limit(1))).first() is not None


async def get_pair_votes(
    session: AsyncSession, pairs: list[Pair], visitor_id: uuid.UUID | None
) -> dict[Pair, dict]:
    """
    {pair: {"up", "down", "mine"}} for every pair asked, pairs nobody voted on get zeros.
    mine is the visitor's own vote: True / False, or None if they haven't voted (or have no cookie yet)
    """
    votes = {pair: {"up": 0, "down": 0, "mine": None} for pair in pairs}
    if not pairs:
        return votes
    # bool_or over the visitor's single row is just that row's value, NULL when there is none
    mine = func.bool_or(PairVote.correct).filter(PairVote.visitor_id == visitor_id) if visitor_id else null()
    stmt = (
        select(
            PairVote.suggestion_id,
            PairVote.patchnote_id,
            func.count().filter(PairVote.correct.is_(True)).label("up"),
            func.count().filter(PairVote.correct.is_(False)).label("down"),
            mine.label("mine"),
        )
        .where(tuple_(PairVote.suggestion_id, PairVote.patchnote_id).in_(pairs))
        .group_by(PairVote.suggestion_id, PairVote.patchnote_id)
    )
    for row in (await session.execute(stmt)).all():
        votes[(row.suggestion_id, row.patchnote_id)] = {"up": row.up, "down": row.down, "mine": row.mine}
    return votes


async def set_pair_vote(
    session: AsyncSession, suggestion_id: int, patchnote_id: int, visitor_id: uuid.UUID, correct: bool
) -> None:
    """
    Insert the visitor's vote or flip the one they already have. ON CONFLICT instead of
    select-then-insert: two quick clicks would both see "no vote" and the second insert would fail
    """
    stmt = insert(PairVote).values(
        suggestion_id=suggestion_id, patchnote_id=patchnote_id, visitor_id=visitor_id, correct=correct
    )
    stmt = stmt.on_conflict_do_update(
        index_elements=[PairVote.suggestion_id, PairVote.patchnote_id, PairVote.visitor_id],
        set_={"correct": correct, "voted_at": func.now()},
    )
    await session.execute(stmt)


async def delete_pair_vote(session: AsyncSession, suggestion_id: int, patchnote_id: int, visitor_id: uuid.UUID) -> None:
    """Take the visitor's vote back; nothing happens if there was none"""
    await session.execute(
        delete(PairVote).where(
            PairVote.suggestion_id == suggestion_id,
            PairVote.patchnote_id == patchnote_id,
            PairVote.visitor_id == visitor_id,
        )
    )

async def add_page_view(
    session: AsyncSession, route: str, path: str, visitor_id: uuid.UUID, source: str | None
) -> None:
    """Record one page open; visited_at is filled by the DB default"""
    session.add(PageView(route=route, path=path, visitor_id=visitor_id, source=source))


async def get_traffic_sources(session: AsyncSession, start: datetime, end: datetime) -> Sequence[Row[tuple]]:
    """Entries into the site per source over the period, the most visitors first.

    Only rows with a source count: NULL is a click inside the site (or a view recorded
    before the column existed), so "views" here means entries, not page views.
    """
    visitors = func.count(distinct(PageView.visitor_id))
    stmt = (
        select(PageView.source, func.count().label("views"), visitors.label("visitors"))
        .where(*_page_view_filters(start, end), PageView.source.is_not(None))
        .group_by(PageView.source)
        .order_by(visitors.desc(), PageView.source)
    )
    result = await session.execute(stmt)
    return result.all()


def _page_view_filters(start: datetime, end: datetime, route: str | None = None, path: str | None = None) -> list:
    """WHERE conditions shared by the stats queries.

    The period is compared on the raw visited_at column (not on date_trunc(visited_at)),
    so Postgres can use ix_page_views_visited_at for the range scan.
    """
    conditions = [PageView.visited_at >= start, PageView.visited_at < end]
    if route is not None:
        conditions.append(PageView.route == route)
    if path is not None:
        conditions.append(PageView.path == path)
    return conditions


async def get_visit_series(
    session: AsyncSession,
    start: datetime,
    end: datetime,
    granularity: str,
    timezone: str,
    route: str | None = None,
    path: str | None = None,
) -> Sequence[Row[tuple]]:
    """Views and unique visitors per hour/day/month bucket; buckets with no visits are absent"""
    # local wall-clock time, so a "day" starts at midnight in the stats timezone, not in UTC
    bucket = func.date_trunc(granularity, PageView.visited_at.op("AT TIME ZONE")(timezone))
    stmt = (
        select(
            bucket.label("bucket"),
            func.count().label("views"),
            func.count(distinct(PageView.visitor_id)).label("visitors"),
        )
        .where(*_page_view_filters(start, end, route, path))
        .group_by(bucket)
        .order_by(bucket)
    )
    result = await session.execute(stmt)
    return result.all()


async def get_visit_totals(
    session: AsyncSession, start: datetime, end: datetime, route: str | None = None, path: str | None = None
) -> Row[tuple]:
    """Views and unique visitors over the whole period.

    Visitors can't be summed from get_visit_series: someone who came on 3 days
    is 1 visitor per day there, but still 1 visitor for the period.
    """
    stmt = select(
        func.count().label("views"),
        func.count(distinct(PageView.visitor_id)).label("visitors"),
    ).where(*_page_view_filters(start, end, route, path))
    result = await session.execute(stmt)
    return result.one()


async def get_route_visits(session: AsyncSession, start: datetime, end: datetime) -> Sequence[Row[tuple]]:
    """Views and visitors per route template ("/", "/player/{nickname}"), most viewed first"""
    views = func.count()
    stmt = (
        select(PageView.route, views.label("views"), func.count(distinct(PageView.visitor_id)).label("visitors"))
        .where(*_page_view_filters(start, end))
        .group_by(PageView.route)
        .order_by(views.desc())
    )
    result = await session.execute(stmt)
    return result.all()


async def get_top_pages(
    session: AsyncSession, start: datetime, end: datetime, limit: int, query: str | None = None
) -> Sequence[Row[tuple]]:
    """Most viewed concrete pages ("/player/_TheLucky_") over the period, optionally only paths containing query"""
    conditions = _page_view_filters(start, end)
    if query:
        # The DB's "C" locale makes plain lower() ASCII-only (see search_users), but lower() under
        # an ICU collation does full Unicode case folding, so no extra path_lower column is needed.
        # autoescape: nicknames are full of "_", which LIKE would otherwise treat as "any character"
        path_lower = func.lower(PageView.path.collate("und-x-icu"))
        conditions.append(path_lower.contains(query.lower(), autoescape=True))

    views = func.count()
    stmt = (
        select(
            PageView.route,
            PageView.path,
            views.label("views"),
            func.count(distinct(PageView.visitor_id)).label("visitors"),
        )
        .where(*conditions)
        .group_by(PageView.route, PageView.path)
        .order_by(views.desc(), PageView.path)
        .limit(limit)
    )
    result = await session.execute(stmt)
    return result.all()


def _forum_month_stats(forum, user_ids=None):
    if forum == "ru":
        return user_month_stats

    post_month = cast(MONTH_UTC, Date)
    topic_month = cast(TOPIC_MONTH_UTC, Date)
    posts = (
        select(
            Post.author_id.label("user_id"),
            post_month.label("month"),
            func.count().label("posts"),
            literal(0).label("topics"),
            func.count().filter(Post.tag.in_(("friendly", "deescalate"))).label("kind_posts"),
            func.count(Post.tag).label("tagged_posts"),
            func.count().filter(Post.post_number > 1).label("replies"),
            func.coalesce(func.sum(Post.like_count).filter(Post.post_number > 1), 0).label("reply_likes"),
            func.coalesce(func.sum(Post.like_count), 0).label("likes"),
        )
        .where(Post.forum == forum, Post.author_id.is_not(None))
        .group_by(Post.author_id, post_month)
    )
    topics = (
        select(
            Topic.author_id.label("user_id"),
            topic_month.label("month"),
            literal(0).label("posts"),
            func.count().label("topics"),
            literal(0).label("kind_posts"),
            literal(0).label("tagged_posts"),
            literal(0).label("replies"),
            literal(0).label("reply_likes"),
            literal(0).label("likes"),
        )
        .where(Topic.forum == forum, Topic.author_id.is_not(None))
        .group_by(Topic.author_id, topic_month)
    )
    if user_ids is not None:
        posts = posts.where(Post.author_id.in_(user_ids))
        topics = topics.where(Topic.author_id.in_(user_ids))
    return union_all(posts, topics).subquery()


async def get_leaders(
    session: AsyncSession, month_from: date | None, month_to: date | None, forum="ru"
) -> dict[str, Row[tuple]]:
    """Leader of each nomination over the months [month_from, month_to], keyed by nomination.

    Counters (posts, topics) are plain sums. Kindness and influence are ratios, and a ratio
    over a handful of posts is noise, so they are smoothed: every player gets k imaginary
    posts at the forum average, (x + k * mean) / (n + k). k is the median n among players
    in the same period, so "too little data" adapts to the slider window by itself.
    Ties go to the lowest user id. A nomination with nobody scoring above zero is left out.
    """
    stats = _forum_month_stats(forum).c
    conditions = [User.forum == forum, User.username.is_not(None), PUBLIC_USER]
    if month_to is not None:
        conditions.append(stats.month <= month_to)
    if month_from is not None:
        conditions.append(stats.month >= month_from)
    period = (
        select(
            stats.user_id,
            func.sum(stats.posts).label("posts"),
            func.sum(stats.topics).label("topics"),
            func.sum(stats.kind_posts).label("kind_posts"),
            func.sum(stats.tagged_posts).label("tagged_posts"),
            func.sum(stats.replies).label("replies"),
            func.sum(stats.reply_likes).label("reply_likes"),
        )
        .join(User, User.id == stats.user_id)
        .where(*conditions)
        .group_by(stats.user_id)
        .cte("period")
    )

    def smoothed(hits, total):
        """(hits + k * forum mean) / (total + k), k = median total of players who have any"""
        k = select(func.percentile_cont(0.5).within_group(total)).where(total > 0).scalar_subquery()
        mean = select(cast(func.sum(hits), Float) / func.nullif(func.sum(total), 0)).scalar_subquery()
        return (hits + k * mean) / (total + k)

    scores = {
        "posts": period.c.posts,
        "topics": period.c.topics,
        "kind": smoothed(period.c.kind_posts, period.c.tagged_posts),
        "influence": smoothed(period.c.reply_likes, period.c.replies),
    }
    nominees = []
    for nomination, score in scores.items():
        winner = (
            select(literal(nomination).label("nomination"), User.username, User.avatar_template)
            .join(period, period.c.user_id == User.id)
            .where(score > 0)
            .order_by(score.desc(), User.id)
            .limit(1)
            .subquery()
        )
        nominees.append(select(winner))
    rows = (await session.execute(union_all(*nominees))).all()
    return {row.nomination: row for row in rows}



async def get_player_totals(session: AsyncSession, user_id: int, forum="ru") -> Row[tuple]:
    """Posts, topics and likes of one player over all available months: the same sums the players catalog shows"""
    stats = _forum_month_stats(forum, (user_id,)).c
    stmt = select(
        func.coalesce(func.sum(stats.posts), 0).label("posts"),
        func.coalesce(func.sum(stats.topics), 0).label("topics"),
        func.coalesce(func.sum(stats.likes), 0).label("likes"),
    ).where(stats.user_id == user_id)
    return (await session.execute(stmt)).one()

def _players(*, include_hidden: bool = False, forum="ru"):
    """
    One row per player with a profile, hidden ones left out, and the totals the catalog shows.
    Counting across all dates keeps activity totals consistent with the player profiles.
    Ideas repeat the "Идеи" card on the profile so the two numbers agree: inside one news an idea
    keeps only its lowest-numbered line (build_architect_topics drops near-duplicates that way),
    then distinct (news, line) pairs are counted (summarize_architect_topics).
    """
    eligible = select(User.id).where(User.forum == forum, _has_suggestions(forum)).cte("eligible_players")
    if forum == "ru":
        stats = user_month_stats.c
    else:
        # All-time catalog totals can use the covering posts index without reading
        # timestamps or moderation fields used by the monthly leader queries.
        eligible_ids = select(eligible.c.id)
        posts = (
            select(Post.author_id.label("user_id"), func.count().label("posts"),
                   literal(0).label("topics"), func.sum(Post.like_count).label("likes"))
            .where(Post.forum == forum, Post.author_id.is_not(None), Post.author_id.in_(eligible_ids))
            .group_by(Post.author_id)
        )
        topics = (
            select(Topic.author_id.label("user_id"), literal(0).label("posts"),
                   func.count().label("topics"), literal(0).label("likes"))
            .where(Topic.forum == forum, Topic.author_id.in_(eligible_ids))
            .group_by(Topic.author_id)
        )
        stats = union_all(posts, topics).subquery().c
    activity = (
        select(
            stats.user_id,
            func.sum(stats.posts).label("posts"),
            func.sum(stats.topics).label("topics"),
            func.sum(stats.likes).label("likes"),
        )
        .join(eligible, eligible.c.id == stats.user_id)
        .group_by(stats.user_id)
        .subquery()
    )
    idea_lines = (
        select(
            Topic.author_id,
            PatchNote.update_id.label("news_id"),
            func.min(PatchNote.num).label("num"),
        )
        .join(eligible, eligible.c.id == Topic.author_id)
        .join(Suggestion, Suggestion.topic_id == Topic.id)
        .join(SuggestionPatchnote, SuggestionPatchnote.suggestion_id == Suggestion.id)
        .join(PatchNote, PatchNote.id == SuggestionPatchnote.patchnote_id)
        # inner join like get_implemented_idea_rows: a line whose news isn't imported isn't on the profile either
        .join(Update, Update.id == PatchNote.update_id)
        .where(*IMPLEMENTED, Topic.forum == forum, Update.lang == forum)
        .group_by(Topic.author_id, Suggestion.id, PatchNote.update_id)
        .subquery()
    )
    unique_lines = select(idea_lines.c.author_id, idea_lines.c.news_id, idea_lines.c.num).distinct().subquery()
    ideas = (
        select(unique_lines.c.author_id, func.count().label("ideas"))
        .group_by(unique_lines.c.author_id)
        .subquery()
    )
    return (
        select(
            User.id.label("user_id"),
            User.username,
            User.avatar_template,
            User.created_at,
            User.last_seen_at,
            func.coalesce(activity.c.posts, 0).label("posts"),
            func.coalesce(activity.c.topics, 0).label("topics"),
            func.coalesce(activity.c.likes, 0).label("likes"),
            func.coalesce(ideas.c.ideas, 0).label("ideas"),
        )
        .join(eligible, eligible.c.id == User.id)
        .outerjoin(activity, activity.c.user_id == User.id)
        .outerjoin(ideas, ideas.c.author_id == User.id)
        .where(*([] if include_hidden else [PUBLIC_USER]))
        .subquery("players")
    )


async def _load_catalog_totals(session: AsyncSession, forum="ru") -> dict[int, dict[str, int]]:
    # Snapshot-only counters. Never cache live visibility or per-visitor permutations.
    players = _players(include_hidden=True, forum=forum)
    rows = (await session.execute(select(
        players.c.user_id, players.c.posts, players.c.topics, players.c.likes, players.c.ideas,
    ))).all()
    return {row.user_id: {name: getattr(row, name) for name in ("posts", "topics", "likes", "ideas")}
            for row in rows}


async def _catalog_players(session: AsyncSession, filters: PlayerFilters, descending_name=False, forum="ru"):
    totals = await catalog_cache.get_or_load(("totals", forum), lambda: _load_catalog_totals(session, forum))
    eligible = {
        user_id: stats for user_id, stats in totals.items()
        if (filters.posts_min is None or stats["posts"] >= filters.posts_min)
        and (filters.posts_max is None or stats["posts"] <= filters.posts_max)
        and (filters.likes_min is None or stats["likes"] >= filters.likes_min)
        and (filters.ideas_min is None or stats["ideas"] >= filters.ideas_min)
    }
    if not eligible:
        return []
    # Re-read visibility and profile metadata on EVERY request, including filter previews
    # and random picks. A concurrent admin hide cannot be resurrected by a cache fill.
    name = User.username.collate("und-x-icu")
    stmt = select(User.id, User.username, User.avatar_template, User.created_at, User.last_seen_at).where(
        User.id.in_(eligible), User.forum == forum, User.username.is_not(None), PUBLIC_USER,
    ).order_by(name.desc() if descending_name else name.asc(), User.username, User.id)
    users = (await session.execute(stmt)).all()
    return [SimpleNamespace(**row._mapping, **eligible[row.id]) for row in users]


async def get_players_page(
    session: AsyncSession,
    filters: PlayerFilters,
    sort: PlayerSort,
    descending: bool,
    offset: int,
    limit: int,
    forum="ru",
) -> tuple[Sequence, int]:
    """Aggregate the snapshot once; filter small totals and check live visibility each time."""
    rows = await _catalog_players(session, filters, descending_name=sort == "name" and descending, forum=forum)
    if sort != "name":
        column = {"registered": "created_at", "last_seen": "last_seen_at"}.get(sort, sort)
        # Stable sort keeps the DB's ICU nickname order for ties, NULL dates last both ways.
        dated = [row for row in rows if getattr(row, column) is not None]
        missing = [row for row in rows if getattr(row, column) is None]
        rows = sorted(dated, key=lambda row: getattr(row, column), reverse=descending) + missing
    return rows[offset:offset + limit], len(rows)


async def pick_random_player(session: AsyncSession, filters: PlayerFilters, forum="ru") -> str | None:
    rows = await _catalog_players(session, filters, forum=forum)
    return random.choice(rows).username if rows else None
