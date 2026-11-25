from fastapi import FastAPI
from fastapi.exceptions import RequestValidationError
from fastapi.staticfiles import StaticFiles
from starlette.exceptions import HTTPException as StarletteHTTPException

from auth.router import router as auth_router
from idea_filters import migrate_idea_filter_cookies
from config import get_settings
from error_handlers import not_found_handler, unhandled_error_handler, validation_error_handler
from middleware import log_requests, track_visits
from routers import admin, architect, catalog, forum, players, search

settings = get_settings()

# docs are a full map of the API, /admin/* included, so outside local dev they are off
app = FastAPI(
    docs_url="/docs" if settings.debug else None,
    redoc_url="/redoc" if settings.debug else None,
    openapi_url="/openapi.json" if settings.debug else None,
)

app.middleware("http")(migrate_idea_filter_cookies)

# connect loggers
app.middleware("http")(log_requests)
# count HTML page opens for the admin visit stats
app.middleware("http")(track_visits)

# error handlers
app.add_exception_handler(RequestValidationError, validation_error_handler)
# Starlette's class, not FastAPI's: unknown URLs raise the Starlette one, which FastAPI's subclass wouldn't catch
app.add_exception_handler(StarletteHTTPException, not_found_handler)
app.add_exception_handler(Exception, unhandled_error_handler)

# send to user browser files (js, css), which he will request, when required
app.mount("/static", StaticFiles(directory="static"), name="static")

#adding routers
app.include_router(auth_router)
app.include_router(admin.router)
app.include_router(architect.router)
app.include_router(catalog.router)
app.include_router(forum.router)
app.include_router(players.router)
app.include_router(search.router)
