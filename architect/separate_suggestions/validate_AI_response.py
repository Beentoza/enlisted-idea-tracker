import json
import re

from helpers.logger import internal_logger as logger


# Gemma sends valid JSON wrapped in a markdown fence even with
# response_mime_type="application/json". Without unwrapping json.loads falls and
# healthy topics look like a refusal of the model - that's how 30 topics of 100
# were lost in the probe (§0.1)
_FENCE_HEAD = re.compile(r"^```[a-zA-Z]*\s*")
# Placeholder of a field name leaking inside its own value: "citata la Villar
# Perosa .455". 1.4% of quotes in §0.3, the same bug as "ЦИТАТА: ..." in §0.1
_FIELD_LEAK = re.compile(r"^(ideya|citata)\s*[:\-]?\s*", re.IGNORECASE)
# same normalization as in _run1_cut_clean_anchors.sql
_NOISE = re.compile(r"[^0-9a-zа-яё]+")
_ELLIPSIS = re.compile(r"\.{2,}|…")
_LATIN_WORD = re.compile(r"[a-z]{2,}")
_LEAK_HEAD = re.compile(r"^[^0-9а-яё]+", re.IGNORECASE)
_HAS_LETTER = re.compile(r"[a-zа-яё]", re.IGNORECASE)
_MAX_DUPES = 3
_MAX_IDEA_LEN = 200


def _unfence(response: str) -> str:
    s = response.strip()
    if s.startswith("```"):
        s = _FENCE_HEAD.sub("", s)
    return s.rstrip("`").strip()


def _normalize(text: str) -> str:
    """Deleting every sign which is not num or english|russian symbol"""
    return _NOISE.sub("", text.lower())


def _anchor_in_body(anchor: str, body: str) -> bool:
    """Check for quotes
    gets:
    - anchor, quote from SLM
    - body, text from topic (formatted)
    returns:
    bool (True if quote is in topic, otherwise False)
    """
    parts = [p for p in (_normalize(p) for p in _ELLIPSIS.split(anchor)) if p]
    return bool(parts) and all(part in body for part in parts)


def _prompt_leak(anchor: str, latin: set[str]) -> bool:
    """True if the quote carries a latin word the topic doesn't have"""
    return any(w not in latin for w in _LATIN_WORD.findall(anchor.lower()))


def _strip_leak(anchor: str, latin: set[str]) -> str:
    """Cutting the leaked prompt words off the head of the quote"""
    head = _LEAK_HEAD.match(anchor)
    if head is None:
        return anchor

    words = _LATIN_WORD.findall(head.group().lower())
    if not words or any(w in latin for w in words):
        return anchor

    tail = anchor[head.end():].strip(" :-\"'“”«»")
    return tail if _HAS_LETTER.search(tail) else anchor


def format_answer(response: str | None, body: str) -> tuple[list[tuple[str, str | None]] | None, int]:
    """Transforming answer into a list of (suggestion, anchor) pairs.

    Returns None if the answer is broken - the topic goes to retry as a whole.
    Partial rescue of a cut off JSON is deliberately not done: an answer that
    stopped in the middle is a loop, and a looping model has already invented
    the ideas standing before the break.

    EMPTY LIST IS NOT None. "No requests to devs" is a legal outcome of a parsed
    topic: zero rows in suggestions, status=True. Caller must check `is None`,
    not truthiness, otherwise a quiet topic burns all its retries.

    Ids are not checked because there are none: the schema is {ideya, citata},
    and num is put by db_suggestion.cut_success from the order of this list.
    """
    if not response:
        logger.warning("empty answer from model")
        return None, 0

    try:
        parsed = json.loads(_unfence(response))
    except json.JSONDecodeError:
        logger.warning("couldn't parse json")
        return None, 0

    if not isinstance(parsed, dict) or not isinstance(parsed.get("ideas"), list):
        logger.warning("json has no 'ideas' list")
        return None, 0

    ideas, seen, dupes, dropped = [], set(), 0, 0
    clean_body = _normalize(body) # title + text_clean, the same body the model got
    body_latin = set(_LATIN_WORD.findall(body.lower())) # whole words: "la" is not a
    # leak in a topic about Lanciafiamme, and normalized body glues words together
    for item in parsed["ideas"]:
        if not isinstance(item, dict):
            logger.warning("idea is not an object")
            dropped += 1
            continue

        suggestion = _FIELD_LEAK.sub("", str(item.get("ideya") or "")).strip()
        if not suggestion:
            logger.warning("idea with empty text")
            dropped += 1
            continue

        key = " ".join(suggestion.lower().split()) # a loop repeats the same idea
        # word for word, so comparing by normalized text and not by the whole string
        if key in seen:
            dupes += 1
            logger.warning(f"duplicate idea ({dupes} in a row): {suggestion[:60]}")
            if dupes >= _MAX_DUPES:
                logger.warning(f"{dupes} duplicates in a row, the model is looping")
                return None, dropped
            dropped += 1
            continue

        dupes = 0
        seen.add(key)

        if len(suggestion) > _MAX_IDEA_LEN:
            logger.warning(f"idea is too long ({len(suggestion)} chars): {suggestion[:60]}")

        # anchor is nullable: a missing quote doesn't spoil the idea itself and
        # it isn't stored anywhere else. Only ideya burns the topic
        anchor = _FIELD_LEAK.sub("", str(item.get("citata") or "")).strip() or None
        if anchor and not _anchor_in_body(anchor, clean_body):
            leak = _prompt_leak(anchor, body_latin)
            stripped = _strip_leak(anchor, body_latin) if leak else anchor

            if stripped != anchor and _anchor_in_body(stripped, clean_body):
                logger.warning(f"prompt leak cut off the quote: {anchor[:60]}")
                anchor = stripped
            elif leak:
                logger.warning(f"prompt leak in quote: {anchor[:60]}")
                anchor = None
            else:
                logger.warning(f"quote is not in the topic: {anchor[:60]}")
                anchor = None
        ideas.append((suggestion, anchor))

    if parsed["ideas"] and not ideas:
        logger.warning("every idea of the answer was dropped")
        return None, dropped

    if dropped:
        logger.warning(f"{dropped} of {len(parsed['ideas'])} rows dropped")
    return ideas, dropped
