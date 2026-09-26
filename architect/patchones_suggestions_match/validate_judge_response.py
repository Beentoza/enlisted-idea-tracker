import re

from helpers.logger import internal_logger as logger

_VERDICTS = {"done", "near", "same", "no"}
_ID_RE = re.compile(r"\d+")


def format_answer(items: list, candidate_ids) -> list[tuple[int, str, str, str]] | None:
    """Turns raw model items into (patchnote_id, relation, scope, judge_expl) tuples.

    Drops items whose id isn't among the sent candidates or whose verdict
    isn't one of the four - schema mode only shapes generation, it doesn't
    validate the string that actually comes back.

    Every candidate needs exactly one surviving verdict (§ prompt), so an
    empty result is always a failure, never a legal "nothing to say".
    """
    candidate_ids = {int(c) for c in candidate_ids}
    verdicts = []
    seen = set()
    for item in items:
        if not isinstance(item, dict):
            continue
        match = _ID_RE.search(str(item.get("id") or ""))
        if not match:
            logger.warning(f"judge item with a bad id: {item.get('id')!r}")
            continue
        pid = int(match.group())
        if pid not in candidate_ids:
            logger.warning(f"judge returned patchnote {pid}, not among sent candidates")
            continue
        if pid in seen:
            logger.warning(f"judge repeated patchnote {pid}, dropping the repeat")
            continue
        verdict = item.get("verdict")
        if verdict not in _VERDICTS:
            logger.warning(f"judge item {pid}: bad verdict {verdict!r}")
            continue
        why = str(item.get("why") or "").strip()
        if not why:
            logger.warning(f"judge item {pid}: empty why")
            continue
        scope = str(item.get("scope") or "").strip()
        seen.add(pid)
        verdicts.append((pid, verdict, scope, why))

    if not verdicts:
        return None
    return verdicts
