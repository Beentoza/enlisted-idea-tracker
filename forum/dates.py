from datetime import datetime


def parse_forum_ts(s):
    """'2026-07-05T14:15:14.746Z' → timezone-aware datetime (UTC).

    The forum returns ISO-8601 time with a 'Z' suffix (= UTC). 'Z' is replaced with
    '+00:00' so that datetime.fromisoformat returns a tz-aware object: it fits a
    DateTime(timezone=True) column directly, and SQL date filters/sorting work on it.

    None / empty string → None (a user may have no last_seen_at).
    """
    if not s:
        return None
    return datetime.fromisoformat(s.replace("Z", "+00:00"))
