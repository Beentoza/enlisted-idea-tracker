from datetime import date

from fastapi import APIRouter, Depends, Request
from sqlalchemy import Row

from config import get_settings
from database.db_functions.suggestion_progress import get_last_data_checked_suggestion
from db.dependencies import get_uow
from db.factory import SessionLocal
from db.queries import (
    get_achievement_counts,
    get_forum_monthly_activity,
    get_forum_monthly_implemented,
    get_forum_monthly_inflow,
    get_forum_monthly_outflow,
    get_forum_monthly_topic_stats,
    get_leaders,
    get_site_settings,
)
from db.uow import UnitOfWork
from schemas import LeaderCard, LeadersResponse
from services.avatars import avatar_url
from services.cache import forum_cache, leaders_cache
from services.leaders import LeadersPeriod, get_leaders_period, parse_month
from services.months import month_range
from templating import templates

router = APIRouter(tags=["forum"])


def _merge_monthly_series(last_month: str, *raw_series: list) -> tuple[list[str], list[list[float]]]:
    """Align several (month, value) series onto one shared list of month labels, up to last_month"""
    keyed_series = [
        {year_month.strftime("%Y-%m"): value for year_month, value in series}
        for series in raw_series
    ]

    all_months = {month for keyed in keyed_series for month in keyed}
    if not all_months:
        return [], [[] for _ in raw_series]

    labels = month_range(min(all_months), min(max(all_months), last_month))
    aligned = [[float(keyed.get(month) or 0) for month in labels] for keyed in keyed_series]
    return labels, aligned


LEADER_AVATAR_SIZE = 96


def _achievements(counts: Row[tuple]) -> dict:
    """Dashboard numbers: the counts as they are, plus the share of patch notes made from players' ideas"""
    share = round(100 * counts.patchnotes_done / counts.patchnotes) if counts.patchnotes else 0
    return {**counts._asdict(), "share": share}


def _leader_cards(leaders: dict[str, Row[tuple]]) -> dict[str, LeaderCard]:
    """Turn get_leaders() rows into the cards shown under the forum chart"""
    return {
        nomination: LeaderCard(username=row.username, avatar_url=avatar_url(row.avatar_template, LEADER_AVATAR_SIZE))
        for nomination, row in leaders.items()
    }


async def _cached_leader_cards(uow: UnitOfWork, month_from: date | None, month_to: date) -> dict[str, LeaderCard]:
    """Leader cards for a month range, computed once per range (the cache is cleared when a player is hidden)"""

    async def load() -> dict[str, LeaderCard]:
        return _leader_cards(await get_leaders(uow.session, month_from, month_to))

    return await leaders_cache.get_or_load((month_from, month_to), load)


@router.get("/api/leaders", response_model=LeadersResponse)
async def forum_leaders(period: LeadersPeriod = Depends(get_leaders_period), uow: UnitOfWork = Depends(get_uow)):
    """Leaders of each nomination for the month range picked on the forum chart slider"""
    return LeadersResponse(leaders=await _cached_leader_cards(uow, period.month_from, period.month_to))


async def _load_forum_charts(uow: UnitOfWork) -> dict[str, list]:
    """Every homepage chart series, aligned on one month axis. The heaviest part of the page"""
    data_end_month = get_settings().data_end_month
    messages_series = await get_forum_monthly_activity(uow.session)
    topic_stats = await get_forum_monthly_topic_stats(uow.session)
    inflow = await get_forum_monthly_inflow(uow.session)
    outflow = await get_forum_monthly_outflow(uow.session)
    implemented = await get_forum_monthly_implemented(uow.session)

    likes_series = [(row.month, row.likes) for row in topic_stats]
    views_series = [(row.month, row.views) for row in topic_stats]
    inflow_series = [(row.month, row.users) for row in inflow]
    outflow_series = [(row.month, row.users) for row in outflow]
    avg_posts_series = [(row.month, row.avg_posts) for row in topic_stats]
    topics_series = [(row.month, row.topics) for row in topic_stats]
    news_series = [(row.month, row.news) for row in topic_stats]
    implemented_series = [(row.month, row.ideas) for row in implemented]

    activity_labels, (
        messages_values,
        likes_values,
        views_values,
        inflow_values,
        outflow_values,
        avg_posts_values,
        topics_values,
        news_values,
        implemented_values,
    ) = _merge_monthly_series(
        data_end_month,
        messages_series,
        likes_series,
        views_series,
        inflow_series,
        outflow_series,
        avg_posts_series,
        topics_series,
        news_series,
        implemented_series,
    )

    return {
        "activity_labels": activity_labels,
        "activity_values": messages_values,
        "likes_values": likes_values,
        "views_values": views_values,
        "inflow_values": inflow_values,
        "outflow_values": outflow_values,
        "avg_posts_values": avg_posts_values,
        "topics_values": topics_values,
        "news_values": news_values,
        "implemented_values": implemented_values,
    }


async def _load_achievements(uow: UnitOfWork) -> dict:
    return _achievements(await get_achievement_counts(uow.session))


@router.get("/")
async def index(request: Request, uow: UnitOfWork = Depends(get_uow)):
    """Render the homepage with forum-wide monthly stats charts"""
    async with SessionLocal() as progress_session:
        await progress_session.connection(execution_options={"isolation_level": "REPEATABLE READ"})
        suggestions_checked_until = await get_last_data_checked_suggestion(progress_session)

    data_end_month = get_settings().data_end_month
    charts = await forum_cache.get_or_load("charts", lambda: _load_forum_charts(uow))
    # never cached: one row by primary key, and an admin toggle has to show up on the next request
    settings = await get_site_settings(uow.session)
    # the dashboard tab is off: don't pay for its counts
    achievements = (
        await forum_cache.get_or_load("achievements", lambda: _load_achievements(uow))
        if settings.section_4_visible
        else None
    )
    # the slider starts at the full range, so the first render shows all-time leaders
    leaders = await _cached_leader_cards(uow, None, parse_month(data_end_month))

    return templates.TemplateResponse(
        request,
        "index.html",
        {
            **charts,
            "suggestions_checked_until": suggestions_checked_until,
            "leaders": leaders,
            "achievements": achievements,
            "section_1_visible": settings.section_1_visible,
            "section_2_visible": settings.section_2_visible,
            "section_3_visible": settings.section_3_visible,
            "section_4_visible": settings.section_4_visible,
        },
    )
