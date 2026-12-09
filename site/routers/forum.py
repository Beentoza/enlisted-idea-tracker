from datetime import date
from typing import Literal
from urllib.parse import urlencode

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from sqlalchemy import Row

from db.dependencies import get_uow
from db.queries import (
    get_achievement_counts,
    get_forum_monthly_activity,
    get_forum_monthly_implemented,
    get_forum_monthly_inflow,
    get_forum_monthly_outflow,
    get_forum_monthly_topic_stats,
    get_leaders,
    get_latest_processed_suggestion_date,
    get_site_settings,
    get_home_stories,
)
from db.uow import UnitOfWork
from schemas import LeaderCard, LeadersResponse
from services.avatars import avatar_url
from services.cache import forum_cache, leaders_cache
from services.leaders import LeadersPeriod, get_leaders_period
from services.months import month_range
from site_language import get_site_language
from templating import templates

router = APIRouter(tags=["forum"])


def _merge_monthly_series(*raw_series: list) -> tuple[list[str], list[list[float]]]:
    """Align several (month, value) series onto the full shared range of month labels"""
    keyed_series = [
        {year_month.strftime("%Y-%m"): value for year_month, value in series}
        for series in raw_series
    ]

    all_months = {month for keyed in keyed_series for month in keyed}
    if not all_months:
        return [], [[] for _ in raw_series]

    labels = month_range(min(all_months), max(all_months))
    aligned = [[float(keyed.get(month) or 0) for month in labels] for keyed in keyed_series]
    return labels, aligned


LEADER_AVATAR_SIZE = 96


def _achievements(counts: Row[tuple]) -> dict:
    """Dashboard numbers: the counts as they are, plus the share of patch notes made from players' ideas"""
    share = round(100 * counts.patchnotes_done / counts.patchnotes) if counts.patchnotes else 0
    return {**counts._asdict(), "share": share}


def _leader_cards(leaders: dict[str, Row[tuple]], forum="ru") -> dict[str, LeaderCard]:
    """Turn get_leaders() rows into the cards shown under the forum chart"""
    return {
        nomination: LeaderCard(
            username=row.username, avatar_url=avatar_url(row.avatar_template, LEADER_AVATAR_SIZE, forum)
        )
        for nomination, row in leaders.items()
    }


async def _cached_leader_cards(
    uow: UnitOfWork, month_from: date | None, month_to: date | None, forum="ru"
) -> dict[str, LeaderCard]:
    """Leader cards for a month range, computed once per range (the cache is cleared when a player is hidden)"""

    async def load() -> dict[str, LeaderCard]:
        return _leader_cards(await get_leaders(uow.session, month_from, month_to, forum), forum)

    return await leaders_cache.get_or_load((forum, month_from, month_to), load)


@router.get("/api/leaders", response_model=LeadersResponse)
async def forum_leaders(
    request: Request, period: LeadersPeriod = Depends(get_leaders_period), uow: UnitOfWork = Depends(get_uow)
):
    """Leaders of each nomination for the month range picked on the forum chart slider"""
    return LeadersResponse(leaders=await _cached_leader_cards(
        uow, period.month_from, period.month_to, get_site_language(request)
    ))


async def _load_forum_charts(uow: UnitOfWork, forum="ru") -> dict[str, list]:
    """Every homepage chart series, aligned on one month axis. The heaviest part of the page"""
    messages_series = await get_forum_monthly_activity(uow.session, forum)
    topic_stats = await get_forum_monthly_topic_stats(uow.session, forum)
    inflow = await get_forum_monthly_inflow(uow.session, forum)
    outflow = await get_forum_monthly_outflow(uow.session, forum)
    implemented = await get_forum_monthly_implemented(uow.session, forum)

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


async def _load_achievements(uow: UnitOfWork, forum="ru") -> dict:
    return _achievements(await get_achievement_counts(uow.session, forum))


@router.get("/api/forum-charts")
async def forum_charts(request: Request, uow: UnitOfWork = Depends(get_uow)):
    settings = await get_site_settings(uow.session)
    if not settings.section_1_visible:
        raise HTTPException(status_code=404)
    forum = get_site_language(request)
    return await forum_cache.get_or_load((forum, "charts"), lambda: _load_forum_charts(uow, forum))


@router.get("/api/home-panel/{panel}", response_class=HTMLResponse)
async def home_panel(
    request: Request,
    panel: Literal["processed-date", "stories", "summary"],
    uow: UnitOfWork = Depends(get_uow),
):
    forum = get_site_language(request)
    if panel == "processed-date":
        value = await get_latest_processed_suggestion_date(uow.session, forum)
        return templates.TemplateResponse(request, "_processed_date.html", {"suggestions_checked_until": value})

    settings = await get_site_settings(uow.session)
    if panel == "stories" and settings.section_3_visible:
        value = await get_home_stories(uow.session, forum)
        return templates.TemplateResponse(request, "_home_stories.html", {"home_stories": value})
    if panel == "summary" and settings.section_4_visible:
        value = await forum_cache.get_or_load((forum, "achievements"), lambda: _load_achievements(uow, forum))
        return templates.TemplateResponse(request, "_achievements.html", {"a": value})
    raise HTTPException(status_code=404)


@router.get("/")
async def index(request: Request, uow: UnitOfWork = Depends(get_uow)):
    """Render the homepage shell. Each tab loads its data when opened."""
    forum = get_site_language(request)
    if forum == "ru" and request.query_params.get("lang") == "en" and request.query_params.get("tab") in (None, "3"):
        query = urlencode([(key, value) for key, value in request.query_params.multi_items() if key != "lang"])
        return RedirectResponse(f"/en/?{query}" if query else "/en/")

    settings = await get_site_settings(uow.session)
    requested_tab = request.query_params.get("tab")
    visible_tabs = {"0", "5"} | {str(i) for i in range(1, 5) if getattr(settings, f"section_{i}_visible")}
    initial_tab = requested_tab if requested_tab in visible_tabs else ("3" if settings.section_3_visible else "0")
    return templates.TemplateResponse(
        request,
        "index.html",
        {
            "initial_tab": initial_tab,
            "section_1_visible": settings.section_1_visible,
            "section_2_visible": settings.section_2_visible,
            "section_3_visible": settings.section_3_visible,
            "section_4_visible": settings.section_4_visible,
        },
    )
