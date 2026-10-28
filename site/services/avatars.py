FORUM_HOST = "https://forum.enlisted.ru"


def avatar_url(avatar_template: str, size: int) -> str:
    """Discourse stores avatars as a path template with a {size} placeholder"""
    return FORUM_HOST + avatar_template.replace("{size}", str(size))
