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


def _unfence(response: str) -> str:
    s = response.strip()
    if s.startswith("```"):
        s = _FENCE_HEAD.sub("", s)
    return s.rstrip("`").strip()


def format_answer(response: str | None) -> list[tuple[str, str | None]] | None:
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
        return None

    try:
        parsed = json.loads(_unfence(response))
    except json.JSONDecodeError:
        logger.warning("couldn't parse json")
        return None

    if not isinstance(parsed, dict) or not isinstance(parsed.get("ideas"), list):
        logger.warning("json has no 'ideas' list")
        return None

    ideas, seen = [], set()
    for item in parsed["ideas"]:
        if not isinstance(item, dict):
            logger.warning("idea is not an object")
            return None

        suggestion = _FIELD_LEAK.sub("", str(item.get("ideya") or "")).strip()
        if not suggestion:
            logger.warning("idea with empty text")
            return None

        key = " ".join(suggestion.lower().split()) # a loop repeats the same idea
        # word for word, so comparing by normalized text and not by the whole string
        if key in seen:
            logger.warning(f"duplicate idea: {suggestion[:60]}")
            return None
        seen.add(key)

        # anchor is nullable: a missing quote doesn't spoil the idea itself and
        # it isn't stored anywhere else. Only ideya burns the topic
        anchor = _FIELD_LEAK.sub("", str(item.get("citata") or "")).strip() or None
        ideas.append((suggestion, anchor))

    return ideas
