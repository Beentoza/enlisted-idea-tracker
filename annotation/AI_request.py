import json
from typing import Literal
from pathlib import Path

from pydantic import BaseModel, Field

import constants
from helpers import AI_requests
from helpers.logger import internal_logger as logger


Tone = Literal[ # one tag per post, model picks exactly one of these
    "neutral",
    "friendly",
    "deescalate",
    "challenge",
    "condescend",
    "dismiss",
    "mock_dev",
]


def request_timeout_ms(llm_model: str) -> int:
    if llm_model == constants.SLM_MODEL:
        return constants.REQUEST_TIMEOUT_MS_SLM
    return constants.REQUEST_TIMEOUT_MS_LLM


# none - theme.id =  0
Fit = Literal["core", "related", "none"]


class ThemeItem(BaseModel):
    id: int  # going from 1
    anchor: str # a quote from message. With this parameter LLM|SLM making less mistakes
    name: str # name of theme by AI


class PostTone(BaseModel):
    post_id: int
    tone: Tone
    theme: int
    fit: Fit

class Cell(BaseModel):
    cell_id: int
    summary: str
    themes: list[ThemeItem] = Field(max_length=8)
    posts: list[PostTone]

class BatchSummary(BaseModel):
    cells: list[Cell]


SYSTEM_INSTRUCTION = (Path(__file__).resolve().parent / "prompt.txt").read_text(encoding="utf-8")


def serialize(cells) -> str:
    """Making from json usual text, so it will be cheaper to AI to read"""
    lines = []
    for cell in cells:
        lines.append(f"===== CELL {cell['cell_id']} =====")
        for post in cell["posts"]:
            text = " ".join((post["text"] or "").split())
            lines.append(f"[{post['post_id']}] {text}")
    return "\n".join(lines)


def compress_LLM(text: str, llm_model, timeout_ms: int | None = None) -> str|None:
    try:
        return AI_requests.LLM_request(
            text,
            prompt=SYSTEM_INSTRUCTION,
            schema=BatchSummary,
            timeout_ms=timeout_ms or request_timeout_ms(llm_model),
        )
    except AI_requests.AnswerTooLong:
        return ""


def compress_SLM(text: str, llm_model, timeout_ms: int | None = None,
                 tokens_input: int = 0) -> str|None:
    try:
        return AI_requests.SLM_request(
            text,
            prompt=SYSTEM_INSTRUCTION,
            schema=BatchSummary,
            prompt_tokens=constants.PROMPT_TOKENS,
            tokens_input=tokens_input,
            timeout_ms=timeout_ms or request_timeout_ms(llm_model),
        )
    except AI_requests.AnswerTooLong:
        return ""


def compress(text: str, llm_model, timeout_ms: int | None = None,
             tokens_input: int = 0) -> str|None:
    if llm_model == constants.SLM_MODEL:
        return compress_SLM(text, llm_model, timeout_ms, tokens_input)
    return compress_LLM(text, llm_model, timeout_ms)




def _check_cells(cells):
    """Проверка, что пост ссылается на верную ячейку в плане формата
    И испралвяет fit, если он выставлен некорректно"""

    for cell in cells:
        ids = {t["id"] for t in (cell.get("themes") or []) if isinstance(t, dict) and "id" in t}
        for post in cell.get("posts") or []:
            try:
                theme = int(post.get("theme") or 0) # if there's theme without id
            except (TypeError, ValueError):
                theme = 0
            if theme not in ids: # if didn't find theme with such id = making theme 0
                theme = 0
            fit = post.get("fit")
            if theme == 0:
                fit = "none"
            elif fit not in ("core", "related"):
                fit = "related"
            post["theme"], post["fit"] = theme, fit
    return cells


def format_answer(response):
    """Transforming answer into JSON"""

    try:
        parsed = json.loads(response)
    except json.JSONDecodeError:
        return None
    if not isinstance(parsed, dict) or "cells" not in parsed:
        return None
    return _check_cells(parsed["cells"])

def partition_cells(cells, parsed):
    """Decides, which cells are ok, bad, partial
    cells - was sent to AI: [{'cell_id': int, 'posts': [{'post_id', 'text'}]}]
    parsed — got from AI:
             [{'cell_id': int, 'themes': [{'id','name'}], 'summary',
               'posts': [{'post_id', 'tone', 'theme', 'fit'}]}]

    Returns (ok, bad, partial):
      ok  — AI lost less than constants.LOST_POSTS_PERCENT posts in total
      bad — when cell wasn't returned
      partial - AI lost more than constants.LOST_POSTS_PERCENT posts in total
    """
    by_id = {}
    dupes = []
    for pc in parsed:
        cid = pc.get("cell_id")
        if cid in by_id:
            dupes.append(cid)
            continue
        by_id[cid] = pc

    sent_cell_ids = {c["cell_id"] for c in cells}
    foreign = set(by_id) - sent_cell_ids
    if foreign:
        logger.warning(f"LLM returned {len(foreign)} foreign cell_id not sent "
                       f"in this request: {sorted(foreign)} (sent "
                       f"{sorted(sent_cell_ids)})")
    if dupes:
        logger.warning(f"LLM returned duplicate cell_id {sorted(set(dupes))}, "
                       f"keeping the first answer for each")

    ok, bad, partial = [], [], []
    for cell in cells:
        sent_ids = {p["post_id"] for p in cell["posts"]}

        got = by_id.get(cell["cell_id"])
        if got is None:
            bad.append(cell)   # AI didn't return this cell
            continue

        got_posts = got.get("posts", [])
        got_ids = {p["post_id"] for p in got_posts}

        if got_ids == sent_ids and len(got_posts) == len(sent_ids):
            ok.append(got)
        else:

            got_valid_ids = sent_ids & got_ids # taking only posts, which exist only in 2 lists
            forgotten = sent_ids - got_valid_ids
            percents = len(forgotten)/ len(sent_ids) * 100

            seen = set()
            valid_posts = []
            for p in got_posts:
                pid = p["post_id"]

                if pid in got_valid_ids and pid not in seen:
                    seen.add(pid)
                    valid_posts.append(p)


            if percents >= constants.LOST_POSTS_PERCENT:
                logger.warning(f"Got {percents} lose "
                               f"(threshold {constants.LOST_POSTS_PERCENT}%)")
                got["posts"] = valid_posts
                partial.append(got)

            else: # if less than constants.LOST_POSTS_PERCENT taking only tones for posts, but cell marking as failed

                got["posts"] = valid_posts
                ok.append(got)


    return ok, bad, partial
