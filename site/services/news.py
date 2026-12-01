import re
from collections import defaultdict, deque
from itertools import pairwise
from typing import Sequence

from sqlalchemy import Row

from database.models import PatchBlock
from services.avatars import avatar_url

# the LLM marks skipped words in a quote with "..." (sometimes the single "…" character)
ELLIPSIS = re.compile(r"\.\.\.|…")


def _find_quote(body: str, proof: str) -> list[tuple[int, int]]:
    """
    Where a patch note's quote sits in its line, as (start, end) spans.
    A quote with "..." is matched piece by piece, in order: "уменьшен шанс ... мотоциклов"
    gives two spans with the skipped words between them left unmarked. [] if it isn't there.
    Case is ignored: the LLM sometimes lowercases the first word ("теперь" for "Теперь").
    """
    # positions in the lowered line are only valid in body while lower() keeps the length,
    # which holds for Cyrillic and Latin but not for every letter ("İ" turns into two characters)
    if len(body.lower()) == len(body):
        body, proof = body.lower(), proof.lower()
    start = body.find(proof)
    if start >= 0:
        return [(start, start + len(proof))]

    spans = []
    position = 0
    for piece in ELLIPSIS.split(proof):
        piece = piece.strip()
        if not piece:
            continue
        start = body.find(piece, position)
        if start < 0:
            return []
        spans.append((start, start + len(piece)))
        position = start + len(piece)
    return spans


def _split_line(body: str, spans: list[tuple[int, int, int]]) -> list[dict]:
    """
    Cut a line into segments, each with the ids of the patch notes whose quotes cover it.
    Quotes may overlap ("деревянных заборов" inside a longer one), so instead of wrapping each
    quote separately, the line is cut at every quote start and end, and each piece lists
    everything that covers it. Neighbouring pieces with the same ids are merged back.
    """
    cuts = sorted({0, len(body), *(start for start, _, _ in spans), *(end for _, end, _ in spans)})
    segments: list[dict] = []
    for start, end in pairwise(cuts):
        ids = [pn_id for span_start, span_end, pn_id in spans if span_start <= start and end <= span_end]
        if segments and segments[-1]["ids"] == ids:
            segments[-1]["text"] += body[start:end]
        else:
            segments.append({"text": body[start:end], "ids": ids})
    return segments


def _line_item(body: str, block: PatchBlock | None, patchnotes: list[Row[tuple]]) -> dict:
    """One text line: quotes are looked up in the line itself, an unfound quote (LLM typo) marks the whole line"""
    spans = []
    for patchnote in patchnotes:
        quote_spans = _find_quote(body, patchnote.proof) or [(0, len(body))]
        spans.extend((start, end, patchnote.id) for start, end in quote_spans)
    return {
        "kind": "line",
        "verdict": block.verdict if block else None,
        "note": block.note if block else None,
        "segments": _split_line(body, spans),
    }


def build_news_body(
    text: str, images: list[dict], blocks: Sequence[PatchBlock], patchnotes: Sequence[Row[tuple]]
) -> dict:
    """
    The news as the LLM saw it, for the news page:
    - "items": text lines and images in reading order. A line carries its block's verdict
      (skip / edit / ...) and note, and is cut into segments by patch note quotes. An image sits
      where updates.images puts it ("after": how many text lines come before it) and carries
      the patch notes the LLM read off it
    - "sheet": rows of the change table some news link to ("Ознакомьтесь с полным списком ниже");
      the text keeps no links, so where the link stood is unknown and the table goes last
    - "unplaced": patch notes whose block wasn't found at all, so nothing gets lost
    Lines with no block (the LLM was never given them) are plain text with verdict None.
    """
    by_block: dict[tuple[str, str], list[Row[tuple]]] = defaultdict(list)
    for patchnote in patchnotes:
        by_block[(patchnote.source, patchnote.source_id)].append(patchnote)

    # text blocks are the lines in order, but match by content: a few lines never got a block,
    # so position alone would shift everything after them. A queue per body keeps repeated
    # lines like "Исправления" in their own order. Image blocks keep the image url as body
    lines_by_body: dict[str, deque[PatchBlock]] = defaultdict(deque)
    image_blocks: dict[str, PatchBlock] = {}
    sheet = []
    for block in blocks:
        if block.source == "text":
            lines_by_body[block.body.strip()].append(block)
        elif block.source == "img":
            image_blocks[block.body] = block
        elif block.source == "sheet":
            sheet.append({
                "cells": [cell.strip() for cell in block.body.split("|")],
                "patchnotes": by_block.pop((block.source, block.source_id), []),
            })

    images_after: dict[int, list[dict]] = defaultdict(list)
    for image in images:
        images_after[image["after"]].append(image)

    def image_items(after: int) -> list[dict]:
        items = []
        for image in images_after.pop(after, []):
            block = image_blocks.get(image["url"])
            items.append({
                "kind": "image",
                "url": image["url"],
                "caption": image.get("caption"),
                "note": block.note if block else None,
                "patchnotes": by_block.pop((block.source, block.source_id), []) if block else [],
            })
        return items

    items = image_items(0)
    for number, raw_line in enumerate(text.split("\n"), start=1):
        body = raw_line.strip()
        if body:
            queue = lines_by_body.get(body)
            block = queue.popleft() if queue else None
            line_patchnotes = by_block.pop((block.source, block.source_id), []) if block else []
            items.append(_line_item(body, block, line_patchnotes))
        items.extend(image_items(number))
    # an "after" past the last line still belongs to this news
    for after in sorted(images_after):
        items.extend(image_items(after))

    unplaced = [patchnote for leftover in by_block.values() for patchnote in leftover]
    return {"items": items, "sheet": sheet, "unplaced": unplaced}


def group_idea_authors(rows: Sequence[Row[tuple]], avatar_size: int, forum="ru") -> list[dict]:
    """
    Players for the news page's right column, from get_news_idea_authors rows: each with the ids of
    the lines their ideas match (the page lights those up on hover). Most lines first, then by nick.
    """
    authors: dict[str, dict] = {}
    for row in rows:
        author = authors.setdefault(row.username, {
            "username": row.username,
            "avatar_url": avatar_url(row.avatar_template, avatar_size, forum) if row.avatar_template else None,
            "has_profile": row.has_profile,
            "ids": set(),
        })
        author["ids"].add(row.patchnote_id)
    result = [{**author, "ids": sorted(author["ids"])} for author in authors.values()]
    result.sort(key=lambda author: (-len(author["ids"]), author["username"].lower()))
    return result

