from fastapi import Request
from fastapi.exception_handlers import http_exception_handler
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, Response
from starlette.exceptions import HTTPException as StarletteHTTPException

from logging_config import logger
from templating import templates


async def not_found_handler(request: Request, exc: StarletteHTTPException) -> Response:
    """
    A page for a person who opened a wrong address, JSON for everything else.
    A browser opening a URL sends Accept: text/html, the site's own fetch() calls send */*,
    so the API keeps its JSON errors without listing the API paths here
    """
    if exc.status_code == 404 and "text/html" in request.headers.get("accept", ""):
        return templates.TemplateResponse(request, "page_not_found.html", status_code=404)
    return await http_exception_handler(request, exc)


async def validation_error_handler(request: Request, exc: RequestValidationError) -> JSONResponse:
    """Reply with a generic 422 when FastAPI request parsing/validation fails"""
    return JSONResponse(status_code=422, content={"error": "Некорректные параметры запроса"})


async def unhandled_error_handler(request: Request, exc: Exception) -> JSONResponse:
    """Log the full traceback and reply with a generic 500 for any other error"""
    logger.exception("Unhandled error on %s %s", request.method, request.url.path)
    return JSONResponse(status_code=500, content={"error": "Внутренняя ошибка сервера"})
