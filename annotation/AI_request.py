import time
import threading
from collections import deque
from helpers.logger import internal_logger as logger
from google import genai
import os
import sys
import json
from typing import Literal
from dotenv import load_dotenv
from google.genai import types, errors
from pydantic import BaseModel, Field
from pathlib import Path
import httpx

import constants


Tone = Literal[ # one tag per post, model picks exactly one of these
    "neutral",
    "friendly",
    "deescalate",
    "challenge",
    "condescend",
    "dismiss",
    "mock_dev",
]

TEMPORARY_ERRORS = {
    'tokens_per_minute': 'GenerateContentInputTokensPerModelPerMinute-FreeTier',
    'req_per_minute': 'GenerateRequestsPerMinutePerProjectPerModel-FreeTier',
}
FULL_ERRORS = {
    'req_per_day': 'GenerateContentRequestsPerModelPerDay-FreeTier',
    'req_per_day_project': 'GenerateRequestsPerDayPerProjectPerModel-FreeTier',
}

def request_timeout_ms(llm_model: str) -> int:
    if llm_model == constants.SLM_MODEL:
        return constants.REQUEST_TIMEOUT_MS_SLM
    return constants.REQUEST_TIMEOUT_MS_LLM

RPD_EXHAUSTED = 4

_tpm_lock = threading.Lock()
_tpm_window: deque[list] = deque() # deque works faster than usual list for deleting first elements ([[X,Y], [Z,W] ....])
# [Time when was created, tokens_count]



def _tpm_reserve(sent: int) -> tuple[list, float]:
    """Taking a place in minute window for request with weight of input_tokens"""
    began = time.monotonic() # better that time.time for intervals
    cap = constants.SLM_TPM_INPUT * constants.PACE_MARGIN # sometimes we has less input tokens then 16k, so we dividing it
    sent = sent + constants.PROMPT_TOKENS # adding prompt tokens, so we know how many input tokens we sent


    with _tpm_lock: # because we have few workers working simultaneously, there's a "lock" to prevent a few
        # workers going inside at once, so they're going 1 by 1

        while True:
            now = time.monotonic()
            while _tpm_window and now - _tpm_window[0][0] >= 60:
                _tpm_window.popleft()

            used = sum(tok for _, tok in _tpm_window) # getting tokens which was sent within 1 minute

            if used + sent <= cap or not _tpm_window: # if new request is under limit, we're making him through
                # empty window - part is heavier than cap itself, it will never fit,
                # so we send it anyway and let it catch 429 on its own
                entry = [now, sent]
                _tpm_window.append(entry)
                return entry, time.monotonic() - began

            time.sleep(60 - (now - _tpm_window[0][0])) # seconds before first list will be deleted


def _tpm_correct(entry: list, actual: int) -> None:
    """
    Function exist to change input tokens before and after request:
    - doesn't work in real code, because SLM works too long (200 seconds approximately)
    and 60 limit disappear faster
    """
    with _tpm_lock:
        entry[1] = actual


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

load_dotenv()
_LLM_PROXY = os.getenv("LLM_PROXY") or None
_http_options = types.HttpOptions(
    timeout=constants.REQUEST_TIMEOUT_MS,
    client_args={"proxy": _LLM_PROXY},
    async_client_args={"proxy": _LLM_PROXY},
)
client = genai.Client(api_key=os.getenv("GOOGLE_API_KEY"), http_options=_http_options)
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


def _make_config(no_thinking: bool, timeout_ms: int | None = None) -> types.GenerateContentConfig:
    """Making config for AI - settings"""
    return types.GenerateContentConfig(
        system_instruction=SYSTEM_INSTRUCTION,
        temperature=0,
        response_mime_type="application/json", # making so model will answer in json format
        response_schema=BatchSummary, # making model to take OUR model of json will look
        thinking_config=types.ThinkingConfig(thinking_budget=0) if no_thinking else None,
        http_options=types.HttpOptions(timeout=timeout_ms) if timeout_ms else None,
    )


def _pause_after_error(error, llm_model, minute_429: int) -> int | None:
    """Identify error"""
    if isinstance(error, httpx.HTTPError):
        logger.warning(f"{llm_model} http error, waiting 20 sec {error}")
        time.sleep(20)
        logger.info(f"{llm_model} resume work")
        return minute_429

    if error.code in (500, 503, 504):
        logger.warning(f"{llm_model} API error, waiting 20 sec {error}")
        time.sleep(20)
        logger.info(f"{llm_model} resume work")
        return minute_429

    if error.code != 429:
        logger.exception(f"{llm_model} UNKOWN API error {error}")
        raise error

    quota_id = None
    for d in error.details["error"]["details"]:
        if d.get("@type", "").endswith("QuotaFailure"):
            quota_id = d["violations"][0]["quotaId"]

    # minute quote
    if quota_id in TEMPORARY_ERRORS.values():
        minute_429 += 1
        if minute_429 >= 8: # should not be longer than cycle itself
            logger.error(
                f"{llm_model}: minute quota rejected the request {minute_429} times "
                f"in a row, it doesn't fit into TPM. Marking the part as failed.")
            return None
        logger.warning(f"{llm_model} minute quota expired, waiting 60 sec")
        time.sleep(60)
        logger.info(f"{llm_model} resume work")
        return minute_429

    # daily quote
    if quota_id in FULL_ERRORS.values():
        logger.warning(f"{llm_model} daily quota expired, exit code {RPD_EXHAUSTED}")
        sys.exit(RPD_EXHAUSTED)

    logger.exception(f"{llm_model} 429 error but quota_id not in anything {quota_id}")
    raise error


def compress_LLM(text: str, llm_model, timeout_ms: int | None = None) -> str|None:
    logger.info(f"Request to LLM from model {llm_model}")

    minute_429 = 0
    last_error = None
    config = _make_config(no_thinking=True, timeout_ms=timeout_ms)

    i = 0
    while True: # making a request until it goes through, sleeping every 10 fails.
        # Sleep is on EVERY 10th fail, not only on the first one: the cell is still
        # taken, so the same cycle takes it to the api again after waking up
        i += 1
        if i % constants.FAILS_BEFORE_SLEEP == 0:
            logger.warning(f"{llm_model} worker sleeping {constants.SLEEP_AFTER_FAILS_SEC // 60} min "
                           f"after {i} failed attempts, last error: {last_error}")
            time.sleep(constants.SLEEP_AFTER_FAILS_SEC)
            logger.info(f"{llm_model} resume work")

        try:
            response = client.models.generate_content(
                model=llm_model,
                contents=text,
                config=config,
            )
            resp_text = response.text
            usage = response.usage_metadata

            if not response.candidates:
                reason = getattr(response.prompt_feedback, "block_reason", None)
                logger.error(f"{llm_model} content denied ({reason})")
                return ""
            finish = response.candidates[0].finish_reason

        except (httpx.HTTPError, errors.APIError) as error:
            last_error = error # only for the log of the sleep, nothing decides on it
            minute_429 = _pause_after_error(error, llm_model, minute_429)
            if minute_429 is None:
                return ""
            continue

        except Exception as error:
            logger.exception(f"{llm_model} UNKOWN error {error}")
            raise

        if finish == types.FinishReason.STOP:
            logger.info(f"[USAGE] {llm_model} in={usage.prompt_token_count} out={usage.candidates_token_count} total={usage.total_token_count}")
            return resp_text

        # if didn't gather the error, then just sending "", it will make cell as "bad"
        logger.error(f"3 Model {llm_model} error {finish}, {usage}")
        return ""


def compress_SLM(text: str, llm_model, timeout_ms: int | None = None,
                 tokens_input: int = 0) -> str|None:
    logger.info(f"Request to LLM from model {llm_model}")

    if tokens_input <= 0:
        raise ValueError(f"{llm_model}: need tokens_input, got {tokens_input}")

    minute_429 = 0
    last_error = None
    config = _make_config(no_thinking=False, timeout_ms=timeout_ms)

    i = 0
    while True: # making a request until it goes through, sleeping every 10 fails.
        # Sleep is on EVERY 10th fail, not only on the first one: the cell is still
        # taken, so the same cycle takes it to the api again after waking up
        i += 1
        if i % constants.FAILS_BEFORE_SLEEP == 0:
            logger.warning(f"{llm_model} worker sleeping {constants.SLEEP_AFTER_FAILS_SEC // 60} min "
                           f"after {i} failed attempts, last error: {last_error}")
            time.sleep(constants.SLEEP_AFTER_FAILS_SEC)
            logger.info(f"{llm_model} resume work")

        slot, waited = _tpm_reserve(tokens_input)
        # slot, waited do not functional in this code, but they were designed for _tpm_correct function
        if waited > 1:
            logger.info(f"{llm_model} waited for minute window {waited:.0f} c, "
                        f"attempt {i}, input tokens ~{tokens_input}")

        try:
            chunks, usage, finish = [], None, None

            for ch in client.models.generate_content_stream(model=llm_model, contents=text, config=config):
                if ch.text:
                    chunks.append(ch.text)
                if ch.usage_metadata:
                    usage = ch.usage_metadata
                if ch.candidates and ch.candidates[0].finish_reason:
                    finish = ch.candidates[0].finish_reason
            resp_text = "".join(chunks)

        except (httpx.HTTPError, errors.APIError) as error:
            last_error = error # only for the log of the sleep, nothing decides on it
            minute_429 = _pause_after_error(error, llm_model, minute_429)
            if minute_429 is None:
                return ""
            continue

        except Exception as error:
            logger.exception(f"{llm_model} UNKOWN error {error}")
            raise

        if finish == types.FinishReason.STOP:
            logger.info(f"[USAGE] {llm_model} in={usage.prompt_token_count} out={usage.candidates_token_count} total={usage.total_token_count}")
            return resp_text

        # if didn't gather the error, then just sending "", it will make cell as "bad"
        logger.error(f"3 Model {llm_model} error {finish}, {usage}")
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
