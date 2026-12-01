from datetime import datetime
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import HTMLResponse
from schemas import PersonalityResponse, ThemeMessagesResponse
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
from services.links import FORUM_TOPIC_URLS
from services.months import month_range
from site_language import get_site_language
from templating import templates
from idea_filters import DEFAULT_MIN_SCORE, FILTERS_COOKIE, MIN_SCORES, IdeaFilters, idea_filters

router = APIRouter(prefix="/player", tags=["players"])

# axes the LLM scored from message texts; the rest are counted from the data, so only these get the * mark
LLM_AXES = {"Резкость", "Вежливость", "Креативность"}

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

EN_AXES = {
    "Резкость": ("Harshness", "The share of harsh posts among all of the player's posts."),
    "Вежливость": ("Politeness", "The share of polite or de-escalating posts among all of the player's posts."),
    "Плодовитость": ("Topics started", "Number of topics started, excluding the Mess Room."),
    "Активность": ("Activity", "Total number of posts."),
    "Популярность": ("Popularity", "Average likes per post, excluding the first post of each topic."),
    "Креативность": (
        "Creativity",
        "Each idea is compared with all other ideas. Ideas that differ more from their closest match score higher. "
        "The player's score is the average across all their ideas.",
    ),
}


def axis_hints(now: datetime, forum="ru") -> list[tuple[str, str | None]]:
    """(label, text) per axis in reveal order; text is None while its pair is still closed"""
    hints = []
    for opens_at, group in AXIS_HINT_GROUPS:
        for axis, text in group.items():
            label, hint = EN_AXES[axis] if forum == "en" else (axis, text)
            hints.append((label, hint if now >= opens_at else None))
    return hints


def personality_scores(user: User, forum="ru") -> dict[str, int]:
    """Radar axes in drawing order; shared by the profile page and the "Сравнить с" overlay"""
    scores = {
        "Резкость": user.harsh_score or 0,
        "Вежливость": user.friendly_score or 0,
        "Плодовитость": user.topic_score or 0,
        "Активность": user.post_score or 0,
        "Популярность": user.like_score or 0,
        "Креативность": user.creativity_score or 0,
    }
    return {EN_AXES[axis][0]: score for axis, score in scores.items()} if forum == "en" else scores


@router.get("/{nickname}/theme/{part_id}/{theme_id}/messages", response_model=ThemeMessagesResponse)
async def theme_messages(
    request: Request, nickname: str, part_id: int, theme_id: int, uow: UnitOfWork = Depends(get_uow)
):
    """Return example forum messages for a theme, shown when a theme is expanded.
    Same visibility rules as the profile page: hidden users or authors without extracted ideas get 404
    """
    forum = get_site_language(request)
    user = await get_user_by_username(uow.session, nickname, forum)
    if user is None:
        raise HTTPException(status_code=404, detail="Player not found" if forum == "en" else "Игрок не найден")
    return {"messages": await get_theme_messages(uow.session, user.id, part_id, theme_id)}


@router.get("/{nickname}/personality", response_model=PersonalityResponse)
async def player_personality(request: Request, nickname: str, uow: UnitOfWork = Depends(get_uow)):
    """Another player's radar for the "Сравнить с" overlay on a profile.
    Same visibility rules as the profile, and nothing while the admin has the radar turned off,
    or the scores hidden on the page would still be one request away
    """
    forum = get_site_language(request)
    settings = await get_site_settings(uow.session)
    if not settings.radar_enabled:
        raise HTTPException(status_code=404, detail="Radar disabled" if forum == "en" else "Радар выключен")
    user = await get_user_by_username(uow.session, nickname, forum)
    if user is None:
        raise HTTPException(status_code=404, detail="Player not found" if forum == "en" else "Игрок не найден")
    return PersonalityResponse(username=user.username, scores=personality_scores(user, forum))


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
    forum = get_site_language(request)
    user = await get_user_by_username(uow.session, nickname, forum)
    if user is None:
        return templates.TemplateResponse(
            request, "not_found.html", {"nickname": nickname}, status_code=404
        )

    avatar = avatar_url(user.avatar_template, 120, forum)
    # a linked Pixelstorm id means the player moved to the Pixelstorm account, otherwise it's still Gaijin's
    account = "PixelStorm" if user.pixelstorm_id is not None else "Gaijin"
    date_format = "%Y-%m-%d" if forum == "en" else "%d.%m.%Y"
    registered_at = user.created_at.strftime(date_format) if user.created_at else None
    last_seen_at = user.last_seen_at.strftime(date_format) if user.last_seen_at else None

    personality = personality_scores(user, forum)
    # keyed by id and looked up only after get_user_by_username, so a hidden player still 404s
    stats = await player_cache.get_or_load(user.id, lambda: _load_player_stats(uow, user.id, forum))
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
            "personality_labels": list(personality),
            "axis_hints": axis_hints(datetime.now(MSK), forum),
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


async def _load_player_stats(uow: UnitOfWork, user_id: int, forum="ru") -> dict:
    """The query-heavy part of a profile: totals, activity chart, themes and implemented ideas"""
    totals = await get_player_totals(uow.session, user_id, forum)
    posts_by_month = {
        row.year_month.strftime("%Y-%m"): row.post_count
        for row in await get_monthly_activity(uow.session, user_id, forum)
    }
    # the table only has months with posts: fill the gaps with zeros, otherwise
    # a few silent years would look like a continuous line on the chart
    activity_labels = month_range(min(posts_by_month), max(posts_by_month)) if posts_by_month else []
    activity_values = [posts_by_month.get(month, 0) for month in activity_labels]

    theme_records = await get_theme_records(uow.session, user_id)

    # every done/near pair, unfiltered: the cache key is only user.id, so a list already cut by
    # one visitor's checkboxes would be served to everyone after them. player_page filters a copy
    idea_rows = await get_implemented_idea_rows(uow.session, user_id, forum)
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
