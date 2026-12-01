from dataclasses import dataclass
from datetime import date

from fastapi import HTTPException, Query, Request

from site_language import get_site_language

MONTH_PATTERN = r"^\d{4}-(0[1-9]|1[0-2])$"


@dataclass(frozen=True)
class LeadersPeriod:
    """Inclusive range of months picked on the forum chart slider; None boundaries mean all available months"""
    month_from: date | None
    month_to: date | None


def parse_month(value: str) -> date:
    """ "2025-03" -> date(2025, 3, 1), the form months are stored in user_month_stats"""
    year, month = value.split("-")
    return date(int(year), int(month), 1)


def get_leaders_period(
    request: Request,
    date_from: str | None = Query(None, pattern=MONTH_PATTERN, description="Первый месяц, YYYY-MM (по умолчанию с начала)"),
    date_to: str | None = Query(None, pattern=MONTH_PATTERN, description="Последний месяц включительно, YYYY-MM"),
) -> LeadersPeriod:
    """Read optional inclusive month boundaries from the query string"""
    month_to = parse_month(date_to) if date_to else None
    month_from = parse_month(date_from) if date_from else None
    if month_from is not None and month_to is not None and month_from > month_to:
        raise HTTPException(status_code=422, detail=(
            "Start month is after the end month"
            if get_site_language(request) == "en" else "Начало периода позже конца"
        ))
    return LeadersPeriod(month_from=month_from, month_to=month_to)
