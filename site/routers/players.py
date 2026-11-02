from dataclasses import dataclass
from datetime import datetime
from typing import Annotated, Literal
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import HTMLResponse
from pydantic import AfterValidator
from schemas import PersonalityResponse, ThemeMessagesResponse
from config import get_settings
from db.dependencies import get_uow
from database.models import User
from db.queries import (
    count_topic_suggestions,
    get_implemented_idea_rows,
    get_monthly_activity,
    get_pair_votes,
    get_player_totals,
    get_site_settings,
    get_theme_messages,
    get_theme_records,
    get_user_by_username,
)
from db.uow import UnitOfWork
from middleware import read_visitor_id
from services.architect import build_architect_topics, build_patch_marks, summarize_architect_topics, verdict_bucket
from services.avatars import avatar_url
from services.cache import player_cache
from services.leaders import parse_month
from services.links import FORUM_TOPIC_URLS
from services.months import month_range
from templating import templates

router = APIRouter(prefix="/player", tags=["players"])

# axes the LLM scored from message texts; the rest are counted from the data, so only these get the * mark
LLM_AXES = {"Резкость", "Вежливость", "Креативность"}

# Qwen's ce_score thresholds on the "Идеи в игре" slider
MIN_SCORES = (2, 2.5, 3, 4, 5)
DEFAULT_MIN_SCORE = 3
SHOW_BUCKETS = ("part", "wide", "near")
# the visitor's gear popover settings, written by player.html's script
FILTERS_COOKIE = "idea_filters"

# what each radar axis means, opened in pairs over time (2026-10-17: a reveal a few hours apart
# gives the forum topic a fresh reason to look). The time check runs on every render, so a pair
# opens by itself without a deploy or restart; pairs still closed show as "скоро"
MSK = ZoneInfo("Europe/Moscow")
AXIS_HINT_GROUPS: list[tuple[datetime, dict[str, str]]] = [
    (datetime(2026, 10, 17, 14, 0, tzinfo=MSK), {
        "Активность": "Количество всех сообщений.",
        "Плодовитость": "Количество созданных тем, не считая «Комнаты отдыха».",
    }),
    (datetime(2026, 10, 17, 20, 0, tzinfo=MSK), {
        "Вежливость": "Доля вежливых или деэскалирующих сообщений среди всех сообщений игрока.",
        "Резкость": "Доля резких сообщений среди всех сообщений игрока.",
    }),
    (datetime(2026, 10, 18, 14, 0, tzinfo=MSK), {
        "Популярность": "Сколько лайков в среднем получают сообщения игрока: чем больше, тем выше. "
                        "Первые сообщения тем не учитываются.",
        "Креативность": "Каждая идея игрока сравнивается по смыслу со всеми другими идеями. Чем дальше "
                        "она от самой похожей, тем выше креативность. Итог — среднее по всем идеям игрока.",
    }),
]


def axis_hints(now: datetime) -> list[tuple[str, str | None]]:
    """(label, text) per axis in reveal order; text is None while its pair is still closed"""
    return [
        (f"*{axis}" if axis in LLM_AXES else axis, text if now >= opens_at else None)
        for opens_at, group in AXIS_HINT_GROUPS
        for axis, text in group.items()
    ]


def personality_scores(user: User) -> dict[str, int]:
    """Radar axes in drawing order; shared by the profile page and the "Сравнить с" overlay"""
    return {
        "Резкость": user.harsh_score or 0,
        "Вежливость": user.friendly_score or 0,
        "Плодовитость": user.topic_score or 0,
        "Активность": user.post_score or 0,
        "Популярность": user.like_score or 0,
        "Креативность": user.creativity_score or 0,
    }


@router.get("/{nickname}/theme/{part_id}/{theme_id}/messages", response_model=ThemeMessagesResponse)
async def theme_messages(
    nickname: str, part_id: int, theme_id: int, uow: UnitOfWork = Depends(get_uow)
):
    """Return example forum messages for a theme, shown when a theme is expanded.
    Same visibility rules as the profile page: hidden or non-eligible users get 404
    """
    user = await get_user_by_username(uow.session, nickname)
    if user is None:
        raise HTTPException(status_code=404, detail="Игрок не найден")
    return {"messages": await get_theme_messages(uow.session, user.id, part_id, theme_id)}


@router.get("/{nickname}/personality", response_model=PersonalityResponse)
async def player_personality(nickname: str, uow: UnitOfWork = Depends(get_uow)):
    """Another player's radar for the "Сравнить с" overlay on a profile.
    Same visibility rules as the profile, and nothing while the admin has the radar turned off,
    or the scores hidden on the page would still be one request away
    """
    settings = await get_site_settings(uow.session)
    if not settings.radar_enabled:
        raise HTTPException(status_code=404, detail="Радар выключен")
    user = await get_user_by_username(uow.session, nickname)
    if user is None:
        raise HTTPException(status_code=404, detail="Игрок не найден")
    return PersonalityResponse(username=user.username, scores=personality_scores(user))


def _check_min_score(value: float) -> float:
    """Only the slider's thresholds; raising here makes FastAPI answer 422 like for any bad query value"""
    if value not in MIN_SCORES:
        raise ValueError(f"min_score must be one of {MIN_SCORES}")
    return value


@dataclass
class IdeaFilters:
    show: list[str]
    min_score: float


def _filters_from_cookie(raw: str | None) -> IdeaFilters:
    """
    Parse the cookie the gear popover writes, "2.5:part.wide" (only cookie-safe characters, no encoding).
    Anything unknown falls back to the default instead of a 422: a cookie left by an older version
    of the page would otherwise break every profile for that visitor until they clear it
    """
    score_part, _, show_part = (raw or "").partition(":")
    try:
        min_score = float(score_part)
    except ValueError:
        min_score = DEFAULT_MIN_SCORE
    if min_score not in MIN_SCORES:
        min_score = DEFAULT_MIN_SCORE
    show = [bucket for bucket in show_part.split(".") if bucket in SHOW_BUCKETS]
    return IdeaFilters(show, min_score)


def idea_filters(
    request: Request,
    show: Annotated[list[Literal["part", "wide", "near"]], Query()] = [],
    min_score: Annotated[float, AfterValidator(_check_min_score)] = DEFAULT_MIN_SCORE,
) -> IdeaFilters:
    """
    The "Идеи в игре" filters: from the URL if it has any, so a shared link opens with its own;
    otherwise the visitor's saved ones from the cookie. Per visitor on purpose, player_cache is one for all
    """
    if "show" in request.query_params or "min_score" in request.query_params:
        return IdeaFilters(show, min_score)
    return _filters_from_cookie(request.cookies.get(FILTERS_COOKIE))


@router.get("/{nickname}", response_class=HTMLResponse)
async def player_page(
    request: Request,
    nickname: str,
    filters: IdeaFilters = Depends(idea_filters),
    uow: UnitOfWork = Depends(get_uow),
):
    """
    Render a player's profile page, or a not-found page if the nickname doesn't exist.
    filters.show adds verdict buckets to the "Идеи в игре" list on top of done + 'вровень',
    filters.min_score drops pairs Qwen scored lower, every bucket included. The card and chart marks ignore both
    """
    user = await get_user_by_username(uow.session, nickname)
    if user is None:
        return templates.TemplateResponse(
            request, "not_found.html", {"nickname": nickname}, status_code=404
        )

    avatar = avatar_url(user.avatar_template, 120)
    # a linked Pixelstorm id means the player moved to the Pixelstorm account, otherwise it's still Gaijin's
    account = "PixelStorm" if user.pixelstorm_id is not None else "Gaijin"
    registered_at = user.created_at.strftime("%d.%m.%Y") if user.created_at else None
    last_seen_at = user.last_seen_at.strftime("%d.%m.%Y") if user.last_seen_at else None

    personality = personality_scores(user)
    # keyed by id and looked up only after get_user_by_username, so a hidden player still 404s
    stats = await player_cache.get_or_load(user.id, lambda: _load_player_stats(uow, user.id))
    settings = await get_site_settings(uow.session)
    # a new list, the cached rows stay whole for the next visitor. No candidate row = no score = never passes
    scored_rows = [
        row for row in stats["idea_rows"] if row.ce_score is not None and row.ce_score >= filters.min_score
    ]
    # a toggle is enabled only for a bucket that has pairs at this threshold
    available = {verdict_bucket(row) for row in scored_rows}
    shown = {"exact", *filters.show}
    architect_topics = build_architect_topics(
        [row for row in scored_rows if verdict_bucket(row) in shown], stats["idea_totals"]
    )
    # outside the cache: the cached part is shared by everyone, "mine" differs per visitor
    pairs = [
        (idea["suggestion_id"], news["patchnote_id"])
        for topic in architect_topics for idea in topic["ideas"] for news in idea["news"]
    ]
    votes = await get_pair_votes(uow.session, pairs, read_visitor_id(request))

    return templates.TemplateResponse(
        request,
        "player.html",
        {
            "nickname": user.username,
            "avatar_url": avatar,
            "account": account,
            "registered_at": registered_at,
            "last_seen_at": last_seen_at,
            "personality": personality,
            # the * is display only: /personality keeps plain axis names as keys
            "personality_labels": [f"*{axis}" if axis in LLM_AXES else axis for axis in personality],
            "axis_hints": axis_hints(datetime.now(MSK)),
            **stats,
            "architect_topics": architect_topics,
            # "suggestion_id:patchnote_id" keys: Jinja can't build a tuple key inline
            "pair_votes": {f"{sid}:{pid}": item for (sid, pid), item in votes.items()},
            "show": filters.show,
            "available_buckets": available,
            "min_score": filters.min_score,
            "min_scores": MIN_SCORES,
            # the gear is highlighted when the list isn't the default one
            "filters_changed": bool(filters.show) or filters.min_score != DEFAULT_MIN_SCORE,
            "filters_cookie": FILTERS_COOKIE,
            "forum_topic_urls": FORUM_TOPIC_URLS,
            "section_1_visible": settings.section_1_visible,
            "section_3_visible": settings.section_3_visible,
            "section_4_visible": settings.section_4_visible,
            "radar_enabled": settings.radar_enabled,
            "activity_chart_enabled": settings.activity_chart_enabled,
        },
    )


async def _load_player_stats(uow: UnitOfWork, user_id: int) -> dict:
    """The query-heavy part of a profile: totals, activity chart, themes and implemented ideas"""
    data_end_month = get_settings().data_end_month
    totals = await get_player_totals(uow.session, user_id, parse_month(data_end_month))
    posts_by_month = {
        row.year_month.strftime("%Y-%m"): row.post_count
        for row in await get_monthly_activity(uow.session, user_id)
        if row.year_month.strftime("%Y-%m") <= data_end_month
    }
    # the table only has months with posts: fill the gaps with zeros, otherwise
    # a few silent years would look like a continuous line on the chart
    activity_labels = month_range(min(posts_by_month), max(posts_by_month)) if posts_by_month else []
    activity_values = [posts_by_month.get(month, 0) for month in activity_labels]

    # cut together with the chart, otherwise the date slider would hide these on first move
    theme_records = [
        record for record in await get_theme_records(uow.session, user_id)
        if record["month"] <= data_end_month
    ]

    # every done/near pair, unfiltered: the cache key is only user.id, so a list already cut by
    # one visitor's checkboxes would be served to everyone after them. player_page filters a copy
    idea_rows = await get_implemented_idea_rows(uow.session, user_id)
    idea_totals = await count_topic_suggestions(uow.session, list({row.topic_pk for row in idea_rows}))
    # the card and the chart marks stay done + 'вровень' with no score threshold, whatever the visitor picks
    exact_topics = build_architect_topics([row for row in idea_rows if verdict_bucket(row) == "exact"], idea_totals)
    architect_summary = summarize_architect_topics(exact_topics)
    patch_marks = build_patch_marks(exact_topics)

    return {
        "totals": totals,
        "activity_labels": activity_labels,
        "activity_values": activity_values,
        "theme_records": theme_records,
        "idea_rows": idea_rows,
        "idea_totals": idea_totals,
        "architect_summary": architect_summary,
        "patch_marks": patch_marks,
    }
