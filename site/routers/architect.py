import uuid
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import HTMLResponse

from db.dependencies import get_uow
from db.queries import (
    delete_pair_vote,
    get_news_blocks,
    get_news_idea_authors,
    get_news_patchnotes,
    get_pair_votes,
    get_patchnote_idea_rows,
    get_site_settings,
    get_update,
    get_updates_page,
    pair_exists,
    set_pair_vote,
    search_patchnotes_page,
)
from db.uow import UnitOfWork
from idea_filters import DEFAULT_MIN_SCORE, FILTERS_COOKIE, MIN_SCORES, IdeaFilters, idea_filters
from middleware import read_visitor_id
from pagination import Pagination, get_pagination
from schemas import (
    IdeaAuthor,
    PairVoteRequest,
    PairVotes,
    PatchnoteIdeasResponse,
    UpdateItem,
    UpdateListResponse,
    PatchnoteSearchItem,
    PatchnoteSearchResponse,
)
from services.architect import pick_idea_authors, verdict_bucket
from services.links import FORUM_TOPIC_URLS, NEWS_URLS
from services.news import build_news_body, group_idea_authors
from site_language import get_site_language
from templating import templates

router = APIRouter(tags=["architect"])

AUTHOR_AVATAR_SIZE = 40  # shown at 20px in the news page's right column, doubled for hi-dpi screens


def _news_language(request: Request, lang: Literal["ru", "en"] | None) -> Literal["ru", "en"]:
    site_lang = get_site_language(request)
    return site_lang if site_lang == "en" or lang is None else lang


def idea_author(row, votes: dict) -> IdeaAuthor:
    return IdeaAuthor(
        username=row.username,
        has_profile=row.has_profile,
        topic_title=row.topic_title,
        topic_url=FORUM_TOPIC_URLS[row.forum].format(row.topic_id),
        topic_created_at=row.topic_created_at.date(),
        topic_likes=row.like_count or 0,
        suggestion_id=row.suggestion_id,
        suggestion=row.suggestion,
        bucket=verdict_bucket(row),
        ce_score=row.ce_score,
        votes=PairVotes(**votes),
    )


def require_visitor_id(request: Request) -> uuid.UUID:
    """
    A vote belongs to the visitor_id cookie, which track_visits sets on the first page open.
    No cookie means the request didn't come from a page of this site: a script, or another site.
    The cookie is SameSite=Lax, so a browser doesn't send it with a PUT/DELETE from someone else's
    page at all, which is what keeps a foreign page from voting in the visitor's name (CSRF)
    """
    visitor_id = read_visitor_id(request)
    if visitor_id is None:
        raise HTTPException(status_code=403, detail=(
            "Open a page on this site to vote"
            if get_site_language(request) == "en" else "Откройте страницу сайта, чтобы голосовать"
        ))
    return visitor_id


@router.get("/api/updates", response_model=UpdateListResponse)
async def list_updates(
    request: Request,
    query: str | None = Query(None, max_length=100, description="Подстрока названия новости"),
    lang: Literal["ru", "en"] | None = None,
    pagination: Pagination = Depends(get_pagination),
    uow: UnitOfWork = Depends(get_uow),
):
    """News for the "Идеи в обновлениях" tab, newest first; what was done is shown on the news page itself"""
    rows, total = await get_updates_page(
        uow.session, query, pagination.offset, pagination.page_size, lang=_news_language(request, lang),
    )
    items = [UpdateItem.model_validate(row) for row in rows]
    return UpdateListResponse(items=items, total=total, page=pagination.page, page_size=pagination.page_size)


@router.get("/api/patchnotes/search", response_model=PatchnoteSearchResponse)
async def search_patchnotes(
    request: Request,
    query: str = Query("", max_length=100),
    kind: Literal["feature", "balance", "bugfix"] | None = None,
    lang: Literal["ru", "en"] | None = None,
    pagination: Pagination = Depends(get_pagination),
    uow: UnitOfWork = Depends(get_uow),
):
    rows, total = await search_patchnotes_page(
        uow.session, query, kind, pagination.offset, pagination.page_size, lang=_news_language(request, lang),
    )
    return PatchnoteSearchResponse(
        items=[PatchnoteSearchItem.model_validate(row) for row in rows],
        total=total, page=pagination.page, page_size=pagination.page_size,
    )


@router.get("/api/patchnotes/{patchnote_id}/ideas", response_model=PatchnoteIdeasResponse)
async def patchnote_ideas(
    request: Request,
    patchnote_id: int,
    offset: int = Query(0, ge=0),
    limit: int = Query(5, ge=1, le=50),
    filters: IdeaFilters = Depends(idea_filters),
    uow: UnitOfWork = Depends(get_uow),
):
    """Page of distinct authors: earliest first, then by topic popularity."""
    rows = await get_patchnote_idea_rows(
        uow.session, patchnote_id, filters, forum=get_site_language(request), check_update_language=True,
    )
    picked, total_authors = pick_idea_authors(rows, popular_limit=None)
    picked = picked[offset:offset + limit]
    pairs = [(row.suggestion_id, patchnote_id) for row in picked]
    votes = await get_pair_votes(uow.session, pairs, read_visitor_id(request))
    authors = [
        idea_author(row, votes[(row.suggestion_id, patchnote_id)])
        for row in picked
    ]
    return PatchnoteIdeasResponse(authors=authors, total_authors=total_authors)


@router.put("/api/pairs/{suggestion_id}/{patchnote_id}/vote", response_model=PairVotes)
async def vote_pair(
    request: Request,
    suggestion_id: int,
    patchnote_id: int,
    payload: PairVoteRequest,
    visitor_id: uuid.UUID = Depends(require_visitor_id),
    uow: UnitOfWork = Depends(get_uow),
):
    """
    Say whether the judge was right to match this idea with this patch note line.
    PUT, not POST: voting twice the same way leaves the same single vote, i.e. the call is idempotent.
    Returns the pair's counts after the vote, so the page doesn't need a second request
    """
    forum = get_site_language(request)
    if not await pair_exists(uow.session, suggestion_id, patchnote_id, forum):
        raise HTTPException(status_code=404, detail="Pair not found" if forum == "en" else "Такой пары нет")
    await set_pair_vote(uow.session, suggestion_id, patchnote_id, visitor_id, payload.correct)
    votes = await get_pair_votes(uow.session, [(suggestion_id, patchnote_id)], visitor_id)
    return PairVotes(**votes[(suggestion_id, patchnote_id)])


@router.delete("/api/pairs/{suggestion_id}/{patchnote_id}/vote", response_model=PairVotes)
async def unvote_pair(
    request: Request,
    suggestion_id: int,
    patchnote_id: int,
    visitor_id: uuid.UUID = Depends(require_visitor_id),
    uow: UnitOfWork = Depends(get_uow),
):
    """Take the visitor's vote back (a second click on the button they chose)"""
    if not await pair_exists(uow.session, suggestion_id, patchnote_id, get_site_language(request)):
        return PairVotes(up=0, down=0, mine=None)
    await delete_pair_vote(uow.session, suggestion_id, patchnote_id, visitor_id)
    votes = await get_pair_votes(uow.session, [(suggestion_id, patchnote_id)], visitor_id)
    return PairVotes(**votes[(suggestion_id, patchnote_id)])


@router.get("/news/{news_id}", response_class=HTMLResponse)
async def news_page(
    request: Request,
    news_id: int,
    lang: Literal["ru", "en"] | None = None,
    patchnote_id: int | None = Query(None, gt=0),
    suggestion_id: int | None = Query(None, gt=0),
    filters: IdeaFilters = Depends(idea_filters),
    uow: UnitOfWork = Depends(get_uow),
):
    """A news item's full text with every patch note quote marked, as the LLM cut it"""
    lang = _news_language(request, lang)
    request.state.template_language = lang
    settings = await get_site_settings(uow.session)
    sidebar = {
        "section_1_visible": settings.section_1_visible,
        "section_2_visible": settings.section_2_visible,
        "section_3_visible": settings.section_3_visible,
        "section_4_visible": settings.section_4_visible,
    }
    update = await get_update(uow.session, news_id, lang=lang)
    if update is None:
        return templates.TemplateResponse(request, "news.html", {"update": None, **sidebar}, status_code=404)

    blocks = await get_news_blocks(uow.session, update.id)
    patchnotes = await get_news_patchnotes(uow.session, update.id, filters, lang)
    news_body = build_news_body(update.text, update.images or [], blocks, patchnotes)
    idea_authors = group_idea_authors(
        await get_news_idea_authors(uow.session, update.id, filters, lang), AUTHOR_AVATAR_SIZE, lang,
    )

    # everything the popover shows, keyed by id; authors themselves are fetched on open
    patchnote_data = {
        row.id: {"text": row.patchnote, "authors": row.authors}
        for row in patchnotes
    }
    # Load exactly this suggestion, even if another idea by the same author would
    # win normal author deduplication. Counts, sidebar and saved filters stay intact.
    shared_pair = None
    pair_requested = patchnote_id is not None or suggestion_id is not None
    if patchnote_id in patchnote_data and suggestion_id is not None:
        rows = await get_patchnote_idea_rows(uow.session, patchnote_id, suggestion_id=suggestion_id, forum=lang)
        if rows:
            pair = (suggestion_id, patchnote_id)
            votes = await get_pair_votes(uow.session, [pair], read_visitor_id(request))
            shared_pair = {
                "patchnote_id": patchnote_id,
                "author": idea_author(rows[0], votes[pair]).model_dump(mode="json"),
            }
    return templates.TemplateResponse(
        request,
        "news.html",
        {
            "update": update,
            "news_url": NEWS_URLS[update.lang].format(update.news_id),
            "news_body": news_body,
            "patchnote_data": patchnote_data,
            "shared_pair": shared_pair,
            "shared_pair_unavailable": pair_requested and shared_pair is None,
            "idea_authors": idea_authors,
            "has_blocks": bool(blocks),
            "show": filters.show,
            "min_score": filters.min_score,
            "min_scores": MIN_SCORES,
            "filters_cookie": FILTERS_COOKIE,
            "filters_changed": bool(filters.show) or filters.min_score != DEFAULT_MIN_SCORE,
            **sidebar,
        },
    )
