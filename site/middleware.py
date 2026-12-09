import re
import time
import uuid
from urllib.parse import urlsplit

from fastapi import Request
from fastapi.routing import APIRoute
from starlette.background import BackgroundTask
from starlette.responses import Response

from db.queries import add_page_view
from db.uow import UnitOfWork
from logging_config import logger

VISITOR_COOKIE = "visitor_id"
VISITOR_COOKIE_MAX_AGE = 60 * 60 * 24 * 365  # a year: long enough to recognise a returning visitor
NOT_TRACKED_PREFIXES = ("/admin", "/auth", "/api/", "/en/api/")
# a client without cookies gets a new visitor_id on every request, so one script walking the site
# looks like thousands of visitors (2026-10-13: a check over every news/profile page gave 3260 in a day,
# Python-urllib and HeadlessChrome weren't listed). "python" covers urllib, requests, aiohttp.
# "(compatible;" is how fetchers announce themselves, no current browser sends it (2026-10-16 launch:
# Google-Read-Aloud fetched profiles 3 times in half a second, each fetch a new "visitor")
BOT_USER_AGENT = re.compile(
    r"bot|crawl|spider|slurp|curl|wget|python|httpx|aiohttp|headless|go-http|java/|okhttp|node-fetch|axios|"
    r"scrapy|libwww|lighthouse|preview|\(compatible;",
    re.IGNORECASE,
)
# ?from= values: short and plain, so a crafted link can't fill the admin table with junk
SOURCE_TAG = re.compile(r"[a-z0-9_-]{1,32}")
DIRECT_SOURCE = "(direct)"  # the parentheses can't occur in a tag or a host, so it never clashes
MAX_SOURCE_LENGTH = 255


async def log_requests(request: Request, call_next):
    """Log system. Shows every HTTP request (get, path, delete)"""
    start = time.perf_counter()
    response = await call_next(request)
    duration_ms = (time.perf_counter() - start) * 1000
    logger.info("%s %s %s %.1fms", request.method, request.url.path, response.status_code, duration_ms)
    return response


async def track_visits(request: Request, call_next):
    """Count every successful open of an HTML page into page_views.

    The insert runs as a BackgroundTask, i.e. after the response is sent,
    so the visitor never waits for it and a DB failure can't break the page.
    """
    response = await call_next(request)

    # filled in by the router during call_next: the matched route, or None for 404s and /static
    route = request.scope.get("route")
    if not _is_page_view(request, response, route):
        return response

    visitor_id = read_visitor_id(request)
    if visitor_id is None:
        visitor_id = uuid.uuid4()
        response.set_cookie(
            VISITOR_COOKIE,
            str(visitor_id),
            max_age=VISITOR_COOKIE_MAX_AGE,
            httponly=True,
            samesite="lax",
        )

    # call_next hands back a fresh streaming response with no background task of its own
    response.background = BackgroundTask(
        _save_page_view, route.path, request.url.path, visitor_id, _traffic_source(request)
    )
    return response


def _traffic_source(request: Request) -> str | None:
    """Where a page view came from, for the admin "Откуда приходят" table.

    1. A ?from= tag on links posted by hand (?from=tg): apps like Telegram and Discord
       open links without a Referer, so a tag is the only way to tell them apart.
    2. The Referer host for links on other sites. Sites usually send only their origin, not the page.
    3. DIRECT_SOURCE when there's no Referer: an app, a bookmark, a typed address.
    A Referer from our own host is a click inside the site, not an entry, so it gets None.
    This relies on Caddy's "Referrer-Policy: same-origin": with no-referrer, inner clicks looked direct.
    """
    tag = request.query_params.get("from", "").lower()
    if SOURCE_TAG.fullmatch(tag):
        return tag

    referer = request.headers.get("referer")
    if not referer:
        return DIRECT_SOURCE
    host = _bare_host(urlsplit(referer).hostname)
    if host == _bare_host(request.url.hostname):
        return None
    return host[:MAX_SOURCE_LENGTH] or DIRECT_SOURCE


def _bare_host(host: str | None) -> str:
    """ "www.Example.com" -> "example.com", so www and the bare domain count as one source"""
    return (host or "").lower().removeprefix("www.")


def _is_page_view(request: Request, response: Response, route) -> bool:
    """A page view is a GET of our own HTML page that rendered fine, made by a human"""
    return (
        request.method == "GET"
        and response.status_code == 200
        # APIRoute = our routers; /docs and the /static mount are plain Starlette routes
        and isinstance(route, APIRoute)
        and response.headers.get("content-type", "").startswith("text/html")
        and not request.url.path.startswith(NOT_TRACKED_PREFIXES)
        and not BOT_USER_AGENT.search(request.headers.get("user-agent", ""))
    )


def read_visitor_id(request: Request) -> uuid.UUID | None:
    """Return the visitor id from the cookie, or None if it's missing or tampered with"""
    raw = request.cookies.get(VISITOR_COOKIE)
    if raw is None:
        return None
    try:
        return uuid.UUID(raw)
    except ValueError:
        return None


async def _save_page_view(route: str, path: str, visitor_id: uuid.UUID, source: str | None) -> None:
    """Background task: losing one view is fine, crashing on it is not"""
    try:
        async with UnitOfWork() as uow:
            await add_page_view(uow.session, route, path, visitor_id, source)
    except Exception:
        logger.exception("Failed to save page view for %s", path)
