import json
import re

from alembic.ddl.base import drop_column
from pydantic_core.core_schema import missing_sentinel_schema

from helpers.logger import internal_logger as logger


# same normalization as in _run1_cut_clean_anchors.sql
_NOISE = re.compile(r"[^0-9a-zа-яё]+")
_ELLIPSIS = re.compile(r"\.{2,}|…")
_MAX_DUPES = 3


def _normalize(text: str) -> str:
    """Deleting every sign which is not num or english|russian symbol"""
    return _NOISE.sub("", text.lower())


def _blank(value) -> bool:
    """True if there is nothing to keep - no field, null, empty or spaces only"""
    return not (value or "").strip()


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


def parse(response: str | None) -> dict | None:
    """Transforming answer into JSON.
    Returns None if the answer is broken.
    """
    if not response:
        logger.warning("empty answer from model")
        return None

    try:
        parsed = json.loads(response)
    except json.JSONDecodeError:
        logger.warning("couldn't parse json")
        return None

    if not isinstance(parsed, dict):
        logger.warning("answer is not an object")
        return None

    for field in ("blocks", "images"):
        if not isinstance(parsed.get(field), list):
            logger.warning(f"json has no '{field}' list")
            return None

    return parsed

def _validate_row_ids(sent_ids, returned_ids):
    """
    Check for correct ids
    - if there's foreign ids, deleting it
    - if there's dupes, deleting it
    - if some ids were missed, adding into special list

    return: ok_ids, missed_ids
    """
    by_id = {}
    dupes = []
    for row in returned_ids:
        if not isinstance(row, dict):
            continue
        rid = row.get("id")
        if rid in by_id:
            dupes.append(rid)
            continue
        by_id[rid] = row

    foreign = set(by_id) - set(sent_ids)
    if foreign:
        logger.warning(f"LLM returned {len(foreign)} foreign id not sent "
                       f"in this request: {sorted(foreign)}")
    if dupes:
        logger.warning(f"LLM returned duplicate id {sorted(set(dupes))}, "
                       f"keeping the first answer for each")

    missing = set(sent_ids) - set(by_id)
    if missing:
        logger.warning(f"LLM lost {len(missing)}: {sorted(missing)}")

    ok = [by_id[i] for i in sent_ids if i in by_id]

    return ok, missing, foreign

def validate_rows_ids(sent_text_ids: dict[str, str], sent_image_ids: dict[str, str], rows) -> tuple[list, list, set, set]:
    """Checking for correct ids to text and images separately
    unite missed ones, because if 1 id is missed, we will abandon answer from AI, so matters only count
    """
    ok_text, missed_text, foreign_text = _validate_row_ids(sent_text_ids, rows["blocks"])
    ok_images, missed_images, foreign_images = _validate_row_ids(sent_image_ids, rows["images"])
    missed = missed_text | missed_images
    foreign = foreign_text | foreign_images

    return ok_text, ok_images, missed, foreign


def image_dupes(image_rows) -> set:
    """Ids the model returned more than once

    return: set of doubled ids, empty if there are none
    """
    seen, dupes = set(), set()
    for row in image_rows:
        if not isinstance(row, dict):
            continue

        rid = row.get("id")
        if rid in seen:
            dupes.add(rid)
        seen.add(rid)

    if dupes:
        logger.warning(f"LLM returned duplicate image id {sorted(dupes)}")

    return dupes


def partition_image_rows(sent_ids, rows, name):
    """
    Check for correct ids for images
    - if there's foreign ids, deleting it
    - if there's dupes, deleting it
    - if some ids were missed, adding into special list

    return: ok_ids, missed_ids
    """
    by_id = {}
    dupes = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        rid = row.get("id")
        if rid in by_id:
            dupes.append(rid)
            continue
        by_id[rid] = row

    foreign = set(by_id) - set(sent_ids)
    if foreign:
        logger.warning(f"LLM returned {len(foreign)} foreign {name} id not sent "
                       f"in this request: {sorted(foreign)}")
    if dupes:
        logger.warning(f"LLM returned duplicate {name} id {sorted(set(dupes))}, "
                       f"keeping the first answer for each")

    missing = set(sent_ids) - set(by_id)
    if missing:
        logger.warning(f"LLM lost {len(missing)} {name}: {sorted(missing)}")

    ok = [by_id[i] for i in sent_ids if i in by_id]
    return ok, missing

def check_anchor(anchor: str, clean_body: str) -> bool:
    """True if the edit is proved by a word for word piece of its own block"""
    if not anchor or not _anchor_in_body(anchor, clean_body):
        logger.warning(f"anchor is not in the block: {anchor[:60]}")
        return False

    return True


def _build_text_edit(item, block_id: str, text: str, anchor: str) -> dict:
    return {"source": "text","source_id": block_id, "proof": anchor, "type": item.get("type"),
            "scope": item.get("scope"), "change": item.get("change"),
            "text": text, "flag": item.get("flag")}

def _build_image_edit(item, image_id: str, text: str, evidence: str) -> dict:
    return {"source": "img", "source_id": image_id, "proof": evidence, "type": item.get("type"),
            "scope": item.get("scope"), "change": item.get("change"),
            "text": text, "flag": item.get("flag")}

def collect_text_edits(rows, blocks: dict[str, str]) -> tuple[list[dict], int]:
    """Walking through the blocks of the answer and keeping the edits which passed."""
    edits, dropped = [], 0
    for block in rows:
        block_id = block["id"]
        clean_body = _normalize(blocks[block_id])

        for item in block.get("edits") or []:
            text = item["text"]

            anchor = str(item.get("anchor") or "").strip()
            if not check_anchor(anchor, clean_body):
                dropped += 1
                continue

            edits.append(_build_text_edit(item, block_id, text, anchor))

    return edits, dropped

def collect_image_edits(rows) -> list[dict]:
    """Walking through the blocks of the answer and keeping the edits which passed."""
    edits = []
    for block in rows:
        block_id = block["id"]

        for item in block.get("edits") or []:
            text = item["text"]

            evidence = str(item.get("evidence") or "").strip()

            edits.append(_build_image_edit(item, block_id, text, evidence))

    return edits


def validate_image_columns(image_rows: list):
    """Check every image response for not existed desc, not proper filled columns"""
    dropped_images = set()
    content_images = []
    decor_images = []
    for image in image_rows:
        verdict = image.get("verdict")
        desc = image.get("desc")
        edits = image.get("edits")
        image_id = image.get("id")
        not_edits = edits is None or len(edits) == 0

        if verdict == 'decor' and not not_edits:
            logger.warning(f"{image_id} have edit on decor image")
            dropped_images.add(image_id)
        elif _blank(desc):
            logger.warning(f"{image_id} don't have desc on {verdict} image")
            dropped_images.add(image_id)

        elif verdict == 'content' and edits is None:
            logger.warning(f"{image_id} don't have edit on content image")
            dropped_images.add(image_id)

        if verdict == 'content' and image_id not in dropped_images:

            if not_edits:
                dropped_images.add(image_id)
            else:
                for i in range(len(edits)):

                    if _blank(edits[i]["evidence"]) or _blank(edits[i]["change"]) or _blank(edits[i]["text"]):
                        logger.warning(f"{image_id} with content image got some of collumns with no text")
                        dropped_images.add(image_id)
                        continue

        if image_id not in dropped_images:
            content_images.append(image) if verdict == 'content' else decor_images.append(image)


    return content_images, decor_images, dropped_images


def validate_text_columns(text_rows: list):
    """Check every block response for not existed reason, not proper filled columns"""
    dropped_blocks = set()
    edit_blocks = []
    skip_blocks = []
    for block in text_rows:
        verdict = block.get("verdict")
        reason = block.get("reason")
        edits = block.get("edits")
        block_id = block.get("id")
        not_edits = edits is None or len(edits) == 0

        if verdict == 'skip' and not not_edits:
            logger.warning(f"{block_id} have edit on skipped block")
            dropped_blocks.add(block_id)
        elif verdict == 'skip' and _blank(reason):
            logger.warning(f"{block_id} don't have reason on skipped block")
            dropped_blocks.add(block_id)

        elif verdict == 'edit' and edits is None:
            logger.warning(f"{block_id} don't have edit on edited block")
            dropped_blocks.add(block_id)

        if verdict == 'edit' and block_id not in dropped_blocks:

            if not_edits:
                dropped_blocks.add(block_id)
            else:
                for i in range(len(edits)):

                    if _blank(edits[i]["anchor"]) or _blank(edits[i]["change"]) or _blank(edits[i]["text"]):
                        logger.warning(f"{block_id} with edited block got some of collumns with no text")
                        dropped_blocks.add(block_id)

        if block_id not in dropped_blocks:
            edit_blocks.append(block) if verdict == 'edit' else skip_blocks.append(block)

    return edit_blocks, skip_blocks, dropped_blocks


def validate_dupes(text_edits, image_edits):
    """Check for dupes
    If dupe is found, we're adding counter and check if it out of max_dupes.
    If limit is reached, we're dropping all patchnote

    Bigger priority we're giving for text notes, because  there's anchor. So if we found dupe text+image, we're saving only text one.
    Check for change and scope. There's no check for type, because type is setted up from change text
    Return only unique ideas

    """
    edits, seen, dupes, dropped = [], set(), 0, 0
    for edit in text_edits + image_edits:
        key = (" ".join((edit.get("change") or "").lower().split()), # an edit is known by
               " ".join((edit.get("scope") or "").lower().split()))  # change + scope, not by text
        if key in seen:
            dupes += 1
            logger.warning(f"duplicate edit ({dupes} in a row): {edit['text'][:60]}")
            if dupes >= _MAX_DUPES:
                logger.warning(f"{dupes} duplicates in a row, the model is looping")
                return None, dropped
            dropped += 1
            continue

        dupes = 0
        seen.add(key)

        edits.append(edit)

    return edits, dropped


def collect_blocks(rows, blocks: dict[str, str], source: str, note_field: str) -> list[dict]:
    by_id = {row["id"]: row for row in rows}
    return [
        {"source": source, "source_id": block_id,
         "verdict": by_id[block_id]["verdict"],
         "note": by_id[block_id].get(note_field),
         "body": body}
        for block_id, body in blocks.items() if block_id in by_id
    ]


def format_answer(response: str | None, text_blocks: dict[str, str],
                  image_blocks: dict[str, str]):
    """Transforming answer into a list of edits.

    EMPTY LIST IS NOT None. A patchnote without a single edit is a legal outcome
    of a parsed topic. Caller must check `is None`, not truthiness, otherwise
    a quiet update burns all its retries.

    blocks - {id: text} of what serialize really sent, the same body the model
    got. Without it there is nothing to check the anchor against.
    """
    parsed = parse(response)
    if parsed is None:
        return None, None, "broken_answer"

    text_content, images_rows, missing, foreign = validate_rows_ids(text_blocks, image_blocks, parsed)
    if missing:
        return None, None, "missing_ids"
    if foreign:
        return None, None, "foreign_ids"

    text_rows, text_skipped, text_dropped = validate_text_columns(text_content)
    if text_dropped:
        return None, None, "empty_field"

    image_content, image_decor, image_dropped = validate_image_columns(images_rows)
    if image_dropped:
        return None, None, "empty_field"

    text_edits, no_anchor = collect_text_edits(text_rows, text_blocks)
    if no_anchor:
        return None, None, "no_anchor"

    image_edits = collect_image_edits(image_content)

    edits, dropped = validate_dupes(text_edits, image_edits)
    if edits is None:
        return None, None, "looping"

    stored = (collect_blocks(text_rows + text_skipped, text_blocks, "text", "reason")
              + collect_blocks(image_content + image_decor, image_blocks, "img", "desc"))

    return edits, stored, None
