import json
import re
import unicodedata

from helpers.logger import internal_logger as logger


# Gemma sends valid JSON wrapped in a markdown fence even with
# response_mime_type="application/json". Without unwrapping json.loads fails and
# healthy topics look like a refusal of the model.
_FENCE_HEAD = re.compile(r"^```[a-zA-Z]*\s*")
# Placeholder of a field name leaking inside its own value: "citata la Villar
# Perosa .455" or "ЦИТАТА: ...".
_FIELD_LEAK = re.compile(r"^(ideya|citata)\s*[:\-]?\s*", re.IGNORECASE)
_NOISE = re.compile(r"[^0-9a-zа-яё]+")
_ELLIPSIS = re.compile(r"\.{2,}|…")
_LATIN_WORD = re.compile(r"[a-z]{2,}")
_LEAK_HEAD = re.compile(r"^[^0-9а-яё]+", re.IGNORECASE)
_HAS_LETTER = re.compile(r"[a-zа-яё]", re.IGNORECASE)
_CYR_LATIN = re.compile(r"^(?:[а-яё]{1,6}[a-z]|[a-z]{1,6}[а-яё])", re.IGNORECASE)
_LEAK_WORDS = re.compile(r"la own|\bown\b|ideasy|ideya|\bideas?\b|JSONObject", re.IGNORECASE)
_STUTTER = re.compile(r"(?<![\w-])(\w+(?: \w+){0,4}) \1(?!\w)")
_RATIO = re.compile(r"\d+ на")
_EAST_ASIAN = re.compile(r"(?<![a-zа-яё])[\u3000-\u9fff\uac00-\ud7af\uff00-\uffef]++(?![a-zа-яё])", re.IGNORECASE)
_JSON_LEAK = re.compile(r'"citata"\s*:|\}\s*,\s*\{')
_CHAR_RUN = re.compile(r"(?![A-ZА-ЯЁ])(.)\1{6}")
_HAS_WORD_CHAR = re.compile(r"\w")
_MAX_DUPES = 3
_MAX_IDEA_LEN = 200
_MIN_IDEA_LEN = 8
_LAST_CYRILLIC = 0x4FF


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


def _foreign_script(text: str) -> bool:
    return any(ord(c) > _LAST_CYRILLIC and unicodedata.category(c)[0] in "LM"
               and not unicodedata.name(c, "").startswith("LATIN") for c in _EAST_ASIAN.sub("", text))


def _stutter(text: str) -> bool:
    return any(not m.group(1).isupper() and _HAS_LETTER.search(m.group(1)) and not _RATIO.fullmatch(m.group(1))
               for m in _STUTTER.finditer(text))


def _too_short(text: str) -> bool:
    return len(text) < _MIN_IDEA_LEN or not _HAS_WORD_CHAR.search(text)


_GARBAGE_MARKERS = (
    ("cyrillic_next_to_latin", lambda t: bool(_CYR_LATIN.search(t))),
    ("leaked_word", lambda t: bool(_LEAK_WORDS.search(t))),
    ("foreign_script", _foreign_script),
    ("repeated_ngram", _stutter),
    ("too_short", _too_short),
    ("json_leak", lambda t: bool(_JSON_LEAK.search(t))),
    ("char_run", lambda t: bool(_CHAR_RUN.search(t))),
)


def _garbage_marker(text: str, *, forum: str = "ru") -> str | None:
    for name, hit in _GARBAGE_MARKERS:
        if name == "leaked_word" and forum == "en":
            if re.search(r"ideasy|ideya|JSONObject", text, re.IGNORECASE):
                return name
        elif hit(text):
            return name
    return None


def format_answer(response: str | None, body: str, *, forum: str = "ru") -> tuple[list[tuple[str, str | None]] | None, int, str | None]:
    """Transforming answer into a list of (suggestion, anchor) pairs.

    Returns None if the answer is broken - the topic goes to retry as a whole.
    Partial rescue of a cut off JSON is deliberately not done: an answer that
    stopped in the middle is a loop, and a looping model has already invented
    the ideas standing before the break.

    An empty list is not None. "No requests to devs" is a legal outcome of a parsed
    topic: zero rows in suggestions, status=True. Caller must check `is None`,
    not truthiness, otherwise a quiet topic burns all its retries.

    Ids are not checked because there are none: the schema is {ideya, citata},
    and num is put by db_suggestion.cut_success from the order of this list.
    """
    if not response:
        logger.warning("empty answer from model")
        return None, 0, None

    try:
        parsed = json.loads(_unfence(response))
    except json.JSONDecodeError:
        logger.warning("couldn't parse json")
        return None, 0, None

    if not isinstance(parsed, dict) or not isinstance(parsed.get("ideas"), list):
        logger.warning("json has no 'ideas' list")
        return None, 0, None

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

        marker = _garbage_marker(suggestion, forum=forum)
        if marker:
            logger.warning(f"garbage idea ({marker}): {suggestion[:60]}")
            return None, dropped, "garbage_idea"

        key = " ".join(suggestion.lower().split()) # a loop repeats the same idea
        # word for word, so comparing by normalized text and not by the whole string
        if key in seen:
            dupes += 1
            logger.warning(f"duplicate idea ({dupes} in a row): {suggestion[:60]}")
            if dupes >= _MAX_DUPES:
                logger.warning(f"{dupes} duplicates in a row, the model is looping")
                return None, dropped, None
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
        return None, dropped, None

    if dropped:
        logger.warning(f"{dropped} of {len(parsed['ideas'])} rows dropped")
    return ideas, dropped, None
