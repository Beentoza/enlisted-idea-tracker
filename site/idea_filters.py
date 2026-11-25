from dataclasses import dataclass
from typing import Annotated, Literal

from fastapi import Query, Request
from pydantic import AfterValidator

# Qwen's ce_score thresholds on the "Идеи в игре" slider
MIN_SCORES = (2, 2.5, 3, 4, 5)
DEFAULT_MIN_SCORE = 3
SHOW_BUCKETS = ("part", "wide", "near")
# the visitor's gear popover settings, written by player.html's script
FILTERS_COOKIE = "idea_filters_v2"
LEGACY_FILTERS_COOKIE = "idea_filters"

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
    show: Annotated[list[Literal["", "part", "wide", "near"]], Query()] = [],
    min_score: Annotated[float, AfterValidator(_check_min_score)] = DEFAULT_MIN_SCORE,
) -> IdeaFilters:
    """
    The "Идеи в игре" filters: from the URL if it has any, so a shared link opens with its own;
    otherwise the visitor's saved ones from the cookie. Per visitor on purpose, player_cache is one for all
    """
    saved = _filters_from_cookie(
        request.cookies.get(FILTERS_COOKIE, request.cookies.get(LEGACY_FILTERS_COOKIE))
    )
    return IdeaFilters(
        [bucket for bucket in show if bucket] if "show" in request.query_params else saved.show,
        min_score if "min_score" in request.query_params else saved.min_score,
    )


async def migrate_idea_filter_cookies(request: Request, call_next):
    response = await call_next(request)
    if request.method != "GET" or not request.url.path.startswith(("/player/", "/news/")):
        return response
    if LEGACY_FILTERS_COOKIE in request.cookies:
        if FILTERS_COOKIE not in request.cookies:
            saved = _filters_from_cookie(request.cookies[LEGACY_FILTERS_COOKIE])
            response.set_cookie(
                FILTERS_COOKIE, f"{saved.min_score:g}:{'.'.join(saved.show)}",
                max_age=31536000, path="/", samesite="lax",
                secure=request.url.scheme == "https",
            )
        for path in ("/", "/player", "/news"):
            response.delete_cookie(LEGACY_FILTERS_COOKIE, path=path)
    return response


