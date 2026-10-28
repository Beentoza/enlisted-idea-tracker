from fastapi import APIRouter, Depends, HTTPException, Query

from auth.dependencies import get_current_admin
from db.dependencies import get_uow
from db.queries import (
    get_route_visits,
    get_site_settings,
    get_top_pages,
    get_traffic_sources,
    get_users_page,
    get_visit_series,
    get_visit_totals,
    set_user_hidden,
    update_site_settings,
)
from db.uow import UnitOfWork
from pagination import Pagination, get_pagination
from schemas import (
    SiteSettingsResponse,
    SiteSettingsUpdate,
    TopPagesResponse,
    TrafficSourcesResponse,
    UserAdminResponse,
    UserHiddenUpdate,
    UserListResponse,
    VisitPoint,
    VisitSeriesResponse,
)
from services.cache import leaders_cache
from services.visits import Granularity, StatsPeriod, bucket_range, get_stats_period

# check valid token every time someone going on /admin/X link
router = APIRouter(prefix="/admin", tags=["admin"], dependencies=[Depends(get_current_admin)])


@router.get("/users", response_model=UserListResponse)
async def list_users(
    query: str | None = Query(None, description="Фильтр по нику"),
    pagination: Pagination = Depends(get_pagination),
    uow: UnitOfWork = Depends(get_uow),
):
    """Return one page of users for the admin panel, optionally filtered by nickname"""
    items, total = await get_users_page(uow.session, pagination.offset, pagination.page_size, query)
    return UserListResponse(items=items, total=total, page=pagination.page, page_size=pagination.page_size)


@router.get("/settings", response_model=SiteSettingsResponse)
async def read_settings(uow: UnitOfWork = Depends(get_uow)):
    """Return the current site settings for the admin panel toggles"""
    return await get_site_settings(uow.session)


@router.patch("/settings", response_model=SiteSettingsResponse)
async def patch_settings(payload: SiteSettingsUpdate, uow: UnitOfWork = Depends(get_uow)):
    """Admin has several boolean parameters, which he can change"""
    fields = payload.model_dump(exclude_unset=True)
    return await update_site_settings(uow.session, fields)


@router.patch("/users/{username}", response_model=UserAdminResponse)
async def patch_user(username: str, payload: UserHiddenUpdate, uow: UnitOfWork = Depends(get_uow)):
    """Admin can change tumbler on user, and it depends if others will see him or not"""
    user = await set_user_hidden(uow.session, username, payload.site_hidden)
    if user is None:
        raise HTTPException(status_code=404, detail="Пользователь не найден")
    # leader cards list players, so they must drop a hidden one. Commit before clearing:
    # otherwise a leaders request landing in between would refill the cache from the old data
    await uow.session.commit()
    leaders_cache.clear()
    return user


@router.get("/stats/visits", response_model=VisitSeriesResponse)
async def visit_series(
    period: StatsPeriod = Depends(get_stats_period),
    granularity: Granularity = Query("day", description="Шаг графика: hour, day или month"),
    route: str | None = Query(None, description="Только этот шаблон маршрута, например /player/{nickname}"),
    path: str | None = Query(None, description="Только эта страница, например /player/_TheLucky_"),
    uow: UnitOfWork = Depends(get_uow),
):
    """Views and unique visitors over time, for the whole site or a single route/page"""
    buckets = bucket_range(period, granularity)
    rows = await get_visit_series(
        uow.session, period.start, period.end, granularity, period.timezone, route, path
    )
    by_bucket = {row.bucket: row for row in rows}
    points = [
        VisitPoint(
            bucket=bucket,
            views=by_bucket[bucket].views if bucket in by_bucket else 0,
            visitors=by_bucket[bucket].visitors if bucket in by_bucket else 0,
        )
        for bucket in buckets
    ]
    totals = await get_visit_totals(uow.session, period.start, period.end, route, path)
    return VisitSeriesResponse(
        date_from=period.date_from,
        date_to=period.date_to,
        granularity=granularity,
        total_views=totals.views,
        total_visitors=totals.visitors,
        points=points,
    )


@router.get("/stats/pages", response_model=TopPagesResponse)
async def top_pages(
    period: StatsPeriod = Depends(get_stats_period),
    limit: int = Query(20, ge=1, le=100, description="Сколько самых посещаемых страниц вернуть"),
    query: str | None = Query(None, max_length=100, description="Только страницы, в пути которых есть эта строка (без учёта регистра)"),
    uow: UnitOfWork = Depends(get_uow),
):
    """Visits per route template and the most viewed concrete pages over the period"""
    routes = await get_route_visits(uow.session, period.start, period.end)
    pages = await get_top_pages(uow.session, period.start, period.end, limit, query)
    return TopPagesResponse(routes=routes, pages=pages)


@router.get("/stats/sources", response_model=TrafficSourcesResponse)
async def traffic_sources(period: StatsPeriod = Depends(get_stats_period), uow: UnitOfWork = Depends(get_uow)):
    """Where visitors entered the site from: ?from= tags, referrer sites, direct"""
    return TrafficSourcesResponse(sources=await get_traffic_sources(uow.session, period.start, period.end))
