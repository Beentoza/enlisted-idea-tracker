from datetime import date, datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict


class SiteSettingsResponse(BaseModel):
    model_config = ConfigDict(frozen=True, from_attributes=True)
    section_1_visible: bool
    section_2_visible: bool
    section_3_visible: bool
    section_4_visible: bool
    radar_enabled: bool
    activity_chart_enabled: bool


class SiteSettingsUpdate(BaseModel):
    model_config = ConfigDict(frozen=True)
    section_1_visible: bool | None = None
    section_2_visible: bool | None = None
    section_3_visible: bool | None = None
    section_4_visible: bool | None = None
    radar_enabled: bool | None = None
    activity_chart_enabled: bool | None = None


class UserHiddenUpdate(BaseModel):
    model_config = ConfigDict(frozen=True)
    site_hidden: bool


class UserAdminResponse(BaseModel):
    model_config = ConfigDict(frozen=True, from_attributes=True)
    username: str
    site_hidden: bool


class UserListResponse(BaseModel):
    model_config = ConfigDict(frozen=True)
    items: list[UserAdminResponse]
    total: int
    page: int
    page_size: int


class SearchResponse(BaseModel):
    model_config = ConfigDict(frozen=True)
    results: list[str]

class ThemeMessages(BaseModel):
    model_config = ConfigDict(frozen=True)
    text: str
    topic_id: int | None
    post_number: int | None

class ThemeMessagesResponse(BaseModel):
    model_config = ConfigDict(frozen=True)
    messages: list[ThemeMessages]


class VisitPoint(BaseModel):
    model_config = ConfigDict(frozen=True)
    bucket: datetime # start of the hour/day/month, local time of settings.stats_timezone
    views: int
    visitors: int


class VisitSeriesResponse(BaseModel):
    model_config = ConfigDict(frozen=True)
    date_from: date
    date_to: date
    granularity: str
    total_views: int
    total_visitors: int
    points: list[VisitPoint]


class RouteVisits(BaseModel):
    model_config = ConfigDict(frozen=True, from_attributes=True)
    route: str
    views: int
    visitors: int


class PageVisits(BaseModel):
    model_config = ConfigDict(frozen=True, from_attributes=True)
    route: str
    path: str
    views: int
    visitors: int


class TopPagesResponse(BaseModel):
    model_config = ConfigDict(frozen=True)
    routes: list[RouteVisits]
    pages: list[PageVisits]


class SourceVisits(BaseModel):
    model_config = ConfigDict(frozen=True, from_attributes=True)
    source: str # a ?from= tag, a referrer host, or "(direct)"
    views: int # entries into the site from this source
    visitors: int


class TrafficSourcesResponse(BaseModel):
    model_config = ConfigDict(frozen=True)
    sources: list[SourceVisits]


class LeaderCard(BaseModel):
    """Who leads a nomination; deliberately without the score, the site doesn't show numbers here"""
    model_config = ConfigDict(frozen=True)
    username: str
    avatar_url: str


class LeadersResponse(BaseModel):
    model_config = ConfigDict(frozen=True)
    leaders: dict[str, LeaderCard] # nomination ("posts", "topics", "kind", "influence") -> leader


class UpdateItem(BaseModel):
    model_config = ConfigDict(frozen=True, from_attributes=True)
    news_id: int
    lang: str
    title: str
    published_at: date
    patchnotes: int
    with_ideas: int


class UpdateListResponse(BaseModel):
    model_config = ConfigDict(frozen=True)
    items: list[UpdateItem]
    total: int
    page: int
    page_size: int


class PatchnoteSearchItem(BaseModel):
    model_config = ConfigDict(frozen=True, from_attributes=True)
    patchnote_id: int
    patchnote: str
    type: str
    news_id: int
    lang: str
    title: str
    published_at: datetime


class PatchnoteSearchResponse(BaseModel):
    items: list[PatchnoteSearchItem]
    total: int
    page: int
    page_size: int


class PairVotes(BaseModel):
    """Votes on one idea <-> patch note match: is the LLM judge right"""
    model_config = ConfigDict(frozen=True)
    up: int # "верно"
    down: int # "неверно"
    mine: bool | None # this visitor's vote, None if they haven't voted


class PairVoteRequest(BaseModel):
    correct: bool


class IdeaAuthor(BaseModel):
    """One "от НИК: ТЕМА" line under a patch note"""
    model_config = ConfigDict(frozen=True)
    username: str
    has_profile: bool # only profile-eligible players get a link to /player/{username}
    topic_title: str
    topic_url: str
    topic_created_at: date
    topic_likes: int
    suggestion_id: int
    suggestion: str
    bucket: Literal["exact", "part", "wide", "near"]
    ce_score: float | None
    votes: PairVotes # on this idea matched with the patch note the card is about


class PatchnoteIdeasResponse(BaseModel):
    model_config = ConfigDict(frozen=True)
    authors: list[IdeaAuthor] # the earliest author first, then the most popular ones
    total_authors: int


class PlayerItem(BaseModel):
    model_config = ConfigDict(frozen=True)
    username: str
    avatar_url: str | None
    posts: int
    topics: int
    likes: int
    ideas: int
    registered_at: date | None
    last_seen_at: date | None


class PlayerListResponse(BaseModel):
    model_config = ConfigDict(frozen=True)
    items: list[PlayerItem]
    total: int
    page: int
    page_size: int


class PersonalityResponse(BaseModel):
    model_config = ConfigDict(frozen=True)
    username: str
    # axis name -> 0..100, in the radar's drawing order
    scores: dict[str, int]

