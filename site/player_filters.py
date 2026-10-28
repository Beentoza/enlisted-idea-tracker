from dataclasses import dataclass
from typing import Literal

from fastapi import Query

PlayerSort = Literal["name", "posts", "topics", "likes", "ideas", "registered", "last_seen"]


@dataclass(frozen=True)
class PlayerFilters:
    posts_min: int | None
    posts_max: int | None
    likes_min: int | None
    ideas_min: int | None


def get_player_filters(
    posts_min: int | None = Query(None, ge=0, description="Сообщений не меньше"),
    posts_max: int | None = Query(None, ge=0, description="Сообщений не больше"),
    likes_min: int | None = Query(None, ge=0, description="Лайков не меньше"),
    ideas_min: int | None = Query(None, ge=0, description="Идей в игре не меньше"),
) -> PlayerFilters:
    """Catalog filters from the query string; shared by the list and the random pick, so both see the same players"""
    return PlayerFilters(posts_min=posts_min, posts_max=posts_max, likes_min=likes_min, ideas_min=ideas_min)
