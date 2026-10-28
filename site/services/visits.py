from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from typing import Literal
from zoneinfo import ZoneInfo

from fastapi import Depends, HTTPException, Query

from config import Settings, get_settings

Granularity = Literal["hour", "day", "month"]
DEFAULT_PERIOD_DAYS = 30
MAX_BUCKETS = 1000  # a chart with more points than this is unreadable anyway


@dataclass(frozen=True)
class StatsPeriod:
    """Inclusive range of local dates the admin is looking at"""
    date_from: date
    date_to: date
    timezone: str

    @property
    def start(self) -> datetime:
        """Local midnight of date_from, as an aware datetime for the visited_at >= start filter"""
        return datetime.combine(self.date_from, time.min, tzinfo=ZoneInfo(self.timezone))

    @property
    def end(self) -> datetime:
        """Local midnight after date_to: exclusive bound, so the whole last day is included"""
        return datetime.combine(self.date_to + timedelta(days=1), time.min, tzinfo=ZoneInfo(self.timezone))


def get_stats_period(
    date_from: date | None = Query(None, description="Первый день периода (по умолчанию 30 дней назад)"),
    date_to: date | None = Query(None, description="Последний день периода включительно (по умолчанию сегодня)"),
    settings: Settings = Depends(get_settings),
) -> StatsPeriod:
    """Read the stats period from the query string, defaulting to the last 30 days"""
    today = datetime.now(ZoneInfo(settings.stats_timezone)).date()
    date_to = date_to or today
    date_from = date_from or date_to - timedelta(days=DEFAULT_PERIOD_DAYS - 1)
    if date_from > date_to:
        raise HTTPException(status_code=422, detail="Начало периода позже конца")
    return StatsPeriod(date_from=date_from, date_to=date_to, timezone=settings.stats_timezone)


def bucket_range(period: StatsPeriod, granularity: Granularity) -> list[datetime]:
    """Every bucket start in the period, as naive local datetimes (what date_trunc returns).

    The DB only returns buckets that had visits; the chart needs the empty ones too,
    otherwise a quiet week would just vanish from the x axis.
    """
    current = datetime.combine(period.date_from, time.min)
    end = datetime.combine(period.date_to + timedelta(days=1), time.min)
    if granularity == "month":
        current = current.replace(day=1)

    buckets = []
    while current < end:
        buckets.append(current)
        if len(buckets) > MAX_BUCKETS:
            raise HTTPException(status_code=422, detail="Слишком много точек: увеличь шаг или сократи период")
        current = _next_bucket(current, granularity)
    return buckets


def _next_bucket(current: datetime, granularity: Granularity) -> datetime:
    """Step to the next bucket start; months have no fixed timedelta, so they're stepped by hand"""
    if granularity == "hour":
        return current + timedelta(hours=1)
    if granularity == "day":
        return current + timedelta(days=1)
    if current.month == 12:
        return current.replace(year=current.year + 1, month=1)
    return current.replace(month=current.month + 1)
