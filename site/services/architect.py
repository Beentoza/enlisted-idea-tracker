from statistics import median
from typing import Sequence

from sqlalchemy import Row


# the judge's verdicts as the profile groups them, best first. "exact" (done + 'вровень') is always
# shown, the other three are the visitor's checkboxes (?show=part&show=wide&show=near)
BUCKETS = ("exact", "part", "wide", "near")


def verdict_bucket(row: Row[tuple]) -> str:
    """Bucket of a get_implemented_idea_rows row: its relation is 'done' or 'near'"""
    if row.relation == "done":
        return "exact" if row.scope == "вровень" else "part"
    return "wide" if row.scope == "правка_общая_просьба_частная" else "near"


def build_architect_topics(rows: Sequence[Row[tuple]], totals: dict[int, int]) -> list[dict]:
    """
    Group flat implemented-idea rows (from get_implemented_idea_rows) into topic -> idea -> news
    for the profile's "Идеи в игре" block. Rules:
    - one entry per idea, the topic shows "done of total" ideas
    - one block per news inside an idea: the line from the best bucket (BUCKETS order),
      ties: the lowest num (drops near-duplicates)
    - days are counted from topic creation to the earliest news of the idea
    - most implemented ideas first, ties: oldest topic first
    """
    topics: dict[int, dict] = {}
    for row in rows:
        topic = topics.setdefault(row.topic_pk, {
            "topic_id": row.topic_id,
            "topic_pk": row.topic_pk,
            "forum": row.forum,
            "title": row.topic_title,
            "created_at": row.topic_created_at,
            "ideas": {},
        })
        idea = topic["ideas"].setdefault(row.suggestion_id, {
            "suggestion_id": row.suggestion_id,
            "num": row.suggestion_num,
            "text": row.suggestion,
            "news": {},
        })
        bucket = verdict_bucket(row)
        rank = (BUCKETS.index(bucket), row.patchnote_num)
        current = idea["news"].get(row.news_id)
        if current is None or rank < current["rank"]:
            idea["news"][row.news_id] = {
                "news_id": row.news_id,
                "lang": getattr(row, "news_lang", "ru"),
                "patchnote_id": row.patchnote_id,
                "num": row.patchnote_num,
                "title": row.news_title,
                "published_at": row.published_at,
                "patchnote": row.patchnote,
                "bucket": bucket,
                "ce_score": row.ce_score,
                "rank": rank,
            }

    architect_topics = []
    for topic in topics.values():
        created_date = topic["created_at"].date()
        ideas = []
        for idea in sorted(topic["ideas"].values(), key=lambda idea: idea["num"]):
            news = sorted(idea["news"].values(), key=lambda item: item["published_at"])
            ideas.append({
                "suggestion_id": idea["suggestion_id"],
                "text": idea["text"],
                "days": (news[0]["published_at"] - created_date).days,
                "news": news,
            })
        architect_topics.append({
            "topic_id": topic["topic_id"],
            "forum": topic["forum"],
            "title": topic["title"],
            "created_at": topic["created_at"],
            "done": len(ideas),
            "total": totals.get(topic["topic_pk"], len(ideas)),
            "ideas": ideas,
        })

    architect_topics.sort(key=lambda topic: (-topic["done"], topic["created_at"]))
    return architect_topics


def summarize_architect_topics(architect_topics: list[dict]) -> dict:
    """
    Totals for the profile card: how many patchnotes match the user's ideas and how long it usually took.
    Counted per patchnote, not per idea: people repeat the same idea in several topics, and one
    change in the game shouldn't count once for every repeat. Each patchnote takes its days from
    the earliest topic that asked for it.
    Median, not mean: a few ideas that waited years would drag the mean far from the typical case.
    """
    days_by_patchnote: dict[tuple[int, int], int] = {}
    for topic in architect_topics:
        created_date = topic["created_at"].date()
        for idea in topic["ideas"]:
            for news in idea["news"]:
                key = (news["news_id"], news["num"])
                waited = (news["published_at"] - created_date).days
                days_by_patchnote[key] = max(waited, days_by_patchnote.get(key, waited))

    days = list(days_by_patchnote.values())
    return {
        "done": len(days),
        "median_days": round(median(days)) if days else None,
    }



def build_patch_marks(architect_topics: list[dict]) -> dict[str, list[dict]]:
    """
    Updates that brought the player's ideas, keyed by the release month "YYYY-MM", for the marks on
    the profile activity chart. Counted like summarize_architect_topics, one per distinct patch note
    line, so the marks add up to the «*идей в игре» number on the card.
    """
    lines: dict[int, set[int]] = {}
    news_by_id: dict[int, dict] = {}
    for topic in architect_topics:
        for idea in topic["ideas"]:
            for news in idea["news"]:
                lines.setdefault(news["news_id"], set()).add(news["num"])
                news_by_id[news["news_id"]] = news

    marks: dict[str, list[dict]] = {}
    for news_id, nums in lines.items():
        news = news_by_id[news_id]
        marks.setdefault(news["published_at"].strftime("%Y-%m"), []).append(
            {"title": news["title"], "ideas": len(nums)}
        )
    for month in marks.values():
        month.sort(key=lambda item: -item["ideas"])
    return marks

def _popularity(row: Row[tuple]) -> tuple:
    """Sort key for a topic: more likes first, then more views, then the older topic"""
    return (row.like_count or 0, row.views or 0, -row.topic_created_at.timestamp(), -row.topic_pk)


def pick_idea_authors(rows: Sequence[Row[tuple]], popular_limit: int | None = 4) -> tuple[list[Row[tuple]], int]:
    """
    Who asked for a patch note line (rows from get_patchnote_idea_rows). Rules:
    - first comes the author of the earliest topic with the idea, whatever its popularity
    - then up to popular_limit other authors (None means all), by likes (ties: views)
    - one line per author: someone repeating the idea in 5 topics is still one person;
      in the popular part they're shown with their most liked topic
    - a topic with several matching ideas shows the one with the lowest num
    Returns the picked rows (the first author at index 0) and how many distinct authors there are in total.
    """
    by_topic: dict[int, Row[tuple]] = {}
    for row in sorted(rows, key=lambda row: row.suggestion_num):
        by_topic.setdefault(row.topic_pk, row)
    if not by_topic:
        return [], 0

    first = min(by_topic.values(), key=lambda row: (row.topic_created_at, row.topic_id, row.topic_pk))
    best_by_author: dict[int, Row[tuple]] = {}
    for row in by_topic.values():
        if row.author_id == first.author_id:
            continue
        current = best_by_author.get(row.author_id)
        if current is None or _popularity(row) > _popularity(current):
            best_by_author[row.author_id] = row

    popular = sorted(best_by_author.values(), key=_popularity, reverse=True)[:popular_limit]
    return [first, *popular], len(best_by_author) + 1
