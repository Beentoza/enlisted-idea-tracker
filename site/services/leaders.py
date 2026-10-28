from dataclasses import dataclass
from datetime import date

from fastapi import Depends, HTTPException, Query

from config import Settings, get_settings

MONTH_PATTERN = r"^\d{4}-(0[1-9]|1[0-2])$"


@dataclass(frozen=True)
class LeadersPeriod:
    """Inclusive range of months picked on the forum chart slider; month_from None means from the start"""
    month_from: date | None
    month_to: date


def parse_month(value: str) -> date:
    """ "2025-03" -> date(2025, 3, 1), the form months are stored in user_month_stats"""
    year, month = value.split("-")
    return date(int(year), int(month), 1)


def get_leaders_period(
    date_from: str | None = Query(None, pattern=MONTH_PATTERN, description="Первый месяц, YYYY-MM (по умолчанию с начала)"),
    date_to: str | None = Query(None, pattern=MONTH_PATTERN, description="Последний месяц включительно, YYYY-MM"),
    settings: Settings = Depends(get_settings),
) -> LeadersPeriod:
    """Read the month range from the query string; the end is capped at data_end_month like the charts"""
    last_month = parse_month(settings.data_end_month)
    month_to = min(parse_month(date_to), last_month) if date_to else last_month
    month_from = parse_month(date_from) if date_from else None
    if month_from is not None and month_from > month_to:
        raise HTTPException(status_code=422, detail="Начало периода позже конца")
    return LeadersPeriod(month_from=month_from, month_to=month_to)
