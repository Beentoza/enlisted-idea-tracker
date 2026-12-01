from typing import Literal

from fastapi import Request


SiteLanguage = Literal["ru", "en"]


def get_site_language(request: Request) -> SiteLanguage:
    path = request.url.path
    return "en" if path == "/en" or path.startswith("/en/") else "ru"


def site_language_context(request: Request) -> dict[str, str]:
    language = getattr(request.state, "template_language", None) or get_site_language(request)
    return {"site_lang": language, "site_prefix": "/en" if language == "en" else ""}
