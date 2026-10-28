from fastapi import APIRouter, Depends, Query
from schemas import SearchResponse
from db.dependencies import get_uow
from db.queries import search_users
from db.uow import UnitOfWork

router = APIRouter(tags=["players"])


@router.get("/search", response_model=SearchResponse)
async def search_players(
    query: str,
    limit: int = Query(10, ge=1, le=50, description="Сколько совпадений вернуть для автодополнения"),
    uow: UnitOfWork = Depends(get_uow),
):
    """Return usernames matching the query, for the search box autocomplete"""
    return {"results": await search_users(uow.session, query, limit)}
