from datetime import datetime


def parse_forum_ts(s):
    """'2026-07-05T14:15:14.746Z' → timezone-aware datetime (UTC).

    Форум отдаёт время в ISO-8601 с суффиксом 'Z' (=UTC). Меняем 'Z' на '+00:00',
    чтобы datetime.fromisoformat вернул tz-aware объект — он ложится прямо в колонку
    DateTime(timezone=True) и по нему работают SQL-фильтры/сортировка по дате.

    None / пустая строка → None (у юзера может не быть last_seen_at).
    """
    if not s:
        return None
    return datetime.fromisoformat(s.replace("Z", "+00:00"))
