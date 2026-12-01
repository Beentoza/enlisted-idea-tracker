from pathlib import Path

from fastapi.templating import Jinja2Templates

from site_language import site_language_context

STATIC_DIR = Path("static")

templates = Jinja2Templates(directory="templates", context_processors=[site_language_context])


def static_url(path: str) -> str:
    """
    /static/{path}?v={file mtime}, for <link>/<script> tags.
    StaticFiles sends no Cache-Control, so browsers guess how long a file stays fresh and keep
    serving the old style.css after it was edited. A new mtime makes a new URL the cache has never seen.
    """
    version = int((STATIC_DIR / path).stat().st_mtime)
    return f"/static/{path}?v={version}"


templates.env.globals["static_url"] = static_url


def thousands(number: int) -> str:
    """12287 -> "12 287": digit groups split by a narrow no-break space, as Russian writes numbers
    (the same thing Intl.NumberFormat("ru-RU") does on the JS side)"""
    return f"{number:,}".replace(",", "\u202f")


templates.env.filters["thousands"] = thousands


def plural(number: int, one: str, few: str, many: str) -> str:
    """Russian ending for a count: 1 игрок, 3 игрока, 5 игроков, 11 игроков, 21 игрок
    (the same rule as pluralize() in static/utils.js)"""
    if number % 10 == 1 and number % 100 != 11:
        return one
    if 2 <= number % 10 <= 4 and not 12 <= number % 100 <= 14:
        return few
    return many


templates.env.filters["plural"] = plural
