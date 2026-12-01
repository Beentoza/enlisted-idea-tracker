from urllib.parse import urljoin

FORUM_HOST = "https://forum.enlisted.ru"
FORUM_HOSTS = {"ru": FORUM_HOST, "en": "https://forum.enlisted.net"}


def avatar_url(avatar_template: str | None, size: int, forum="ru") -> str:
    """Discourse stores avatars as a path template with a {size} placeholder"""
    if not avatar_template:
        return ""
    return urljoin(FORUM_HOSTS[forum], avatar_template.replace("{size}", str(size)))
