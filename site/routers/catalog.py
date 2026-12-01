from typing import Literal
from urllib.parse import quote

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import RedirectResponse

from db.dependencies import get_uow
from db.queries import get_players_page, pick_random_player
from db.uow import UnitOfWork
from pagination import Pagination, get_pagination
from player_filters import PlayerFilters, PlayerSort, get_player_filters
from schemas import PlayerItem, PlayerListResponse
from services.avatars import avatar_url
from site_language import get_site_language

router = APIRouter(tags=["catalog"])

PLAYER_AVATAR_SIZE = 48  # shown at 24px, doubled for sharp avatars on hi-dpi screens


@router.get("/api/players", response_model=PlayerListResponse)
async def list_players(
    request: Request,
    filters: PlayerFilters = Depends(get_player_filters),
    sort: PlayerSort = Query("posts", description="Колонка сортировки"),
    order: Literal["asc", "desc"] = Query("desc", description="Направление сортировки"),
    pagination: Pagination = Depends(get_pagination),
    uow: UnitOfWork = Depends(get_uow),
):
    """Players catalog for the "Игроки" tab: totals per player, filtered and sorted"""
    forum = get_site_language(request)
    rows, total = await get_players_page(
        uow.session, filters, sort, order == "desc", pagination.offset, pagination.page_size, forum
    )
    items = [
        PlayerItem(
            username=row.username,
            avatar_url=avatar_url(row.avatar_template, PLAYER_AVATAR_SIZE, forum) if row.avatar_template else None,
            posts=row.posts,
            topics=row.topics,
            likes=row.likes,
            ideas=row.ideas,
            registered_at=row.created_at.date() if row.created_at else None,
            last_seen_at=row.last_seen_at.date() if row.last_seen_at else None,
        )
        for row in rows
    ]
    return PlayerListResponse(items=items, total=total, page=pagination.page, page_size=pagination.page_size)


@router.get("/players/random")
async def random_player(
    request: Request, filters: PlayerFilters = Depends(get_player_filters), uow: UnitOfWork = Depends(get_uow)
):
    """
    Redirect to a random player's profile, among those matching the catalog filters.
    A redirect, not JSON: the dice is then a plain link that works without any JS,
    and the filters ride along in its query string.
    """
    forum = get_site_language(request)
    username = await pick_random_player(uow.session, filters, forum)
    if username is None:
        raise HTTPException(status_code=404, detail=(
            "No players match these filters" if forum == "en" else "Нет игроков под эти фильтры"
        ))
    # 303 "see other": the answer to this request lives at another address, go GET it there.
    # no-store, or the browser could reuse the same redirect and the dice would stop rolling
    prefix = "/en" if forum == "en" else ""
    return RedirectResponse(
        f"{prefix}/player/{quote(username, safe='')}", status_code=303, headers={"Cache-Control": "no-store"}
    )
