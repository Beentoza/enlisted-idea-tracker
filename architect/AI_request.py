import time
import threading
from collections import deque
from helpers.logger import internal_logger as logger
from google import genai
import os
import sys
from dotenv import load_dotenv
from google.genai import types, errors
from pydantic import BaseModel
from pathlib import Path
import httpx

import constants


TEMPORARY_ERRORS = {
    'tokens_per_minute': 'GenerateContentInputTokensPerModelPerMinute-FreeTier',
    'req_per_minute': 'GenerateRequestsPerMinutePerProjectPerModel-FreeTier',
}
FULL_ERRORS = {
    'req_per_day': 'GenerateContentRequestsPerModelPerDay-FreeTier',
    'req_per_day_project': 'GenerateRequestsPerDayPerProjectPerModel-FreeTier',
}

RPD_EXHAUSTED = 4


class AnswerTooLong(Exception):
    """MAX_TOKENS: the answer didn't fit the ceiling, a retry gives the same one"""

_tpm_lock = threading.Lock()
_tpm_window: deque[list] = deque() # own window, not the one from annotation: there
# _tpm_reserve adds constants.PROMPT_TOKENS (4450), here the prompt weighs 800


def _tpm_reserve(sent: int) -> tuple[list, float]:
    """Taking a place in minute window for request with weight of input_tokens"""
    began = time.monotonic() # better that time.time for intervals
    cap = constants.SLM_TPM_INPUT * constants.PACE_MARGIN
    sent = sent + constants.CUT_PROMPT_TOKENS # without a batch prompt is 3/4 of the request

    with _tpm_lock: # 5 workers going 1 by 1, same lock as in annotation

        while True:
            now = time.monotonic()
            while _tpm_window and now - _tpm_window[0][0] >= 60:
                _tpm_window.popleft()

            used = sum(tok for _, tok in _tpm_window)

            if used + sent <= cap or not _tpm_window:
                entry = [now, sent]
                _tpm_window.append(entry)
                return entry, time.monotonic() - began

            time.sleep(60 - (now - _tpm_window[0][0]))


def _tpm_correct(entry: list, actual: int) -> None:
    """Replacing the estimate with the real input tokens of the answered request.

    In annotation this one is dead: SLM answers 200 seconds and its entry leaves
    the window before the correction can matter. Here Gemma answers in 3-20
    seconds, so the entry is still inside the minute and the estimate blocks the
    window instead of the fact. tokens_input is counted by CHARS_PER_TOKEN and
    misses by 4% (§0.3), the prompt tax is a flat guess — both are corrected here
    at once.
    """
    with _tpm_lock:
        entry[1] = actual


class Idea(BaseModel):
    ideya: str # the idea itself, worded as a patch note line
    citata: str # verbatim quote from the topic, goes to suggestions.anchor


class Cut(BaseModel):
    ideas: list[Idea] # empty list = topic has no requests to devs, it's a legal answer


load_dotenv()
_LLM_PROXY = os.getenv("LLM_PROXY") or None
_http_options = types.HttpOptions(
    timeout=constants.CUT_REQUEST_TIMEOUT_MS,
    client_args={"proxy": _LLM_PROXY},
    async_client_args={"proxy": _LLM_PROXY},
)
client = genai.Client(api_key=os.getenv("GOOGLE_API_KEY"), http_options=_http_options)
# _en, not the russian one: constants.CUT_PROMPT_TOKENS is weighed on it and
# measurements §0.3 are taken on it
SYSTEM_INSTRUCTION = (Path(__file__).resolve().parent / "cut_prompt_en.txt").read_text(encoding="utf-8")


def serialize(topic) -> str:
    """Making from dict the same text the measurements were taken on"""
    return f"ЗАГОЛОВОК: {topic['title']}\n\nТЕКСТ:\n{topic['text_clean']}"


def _make_config() -> types.GenerateContentConfig:
    """Making config for AI - settings"""
    return types.GenerateContentConfig(
        system_instruction=SYSTEM_INSTRUCTION,
        temperature=0,
        response_mime_type="application/json",
        response_schema=Cut, # without a schema Gemma retells the rules out loud and
        # dies in MAX_TOKENS before the first idea - 38 topics of 100 (§0.1)
        max_output_tokens=constants.CUT_TOKENS_OUTPUT, # tight on purpose: 28 of 32
        # broken answers are looping, the ceiling limits the price of a loop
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
        if minute_429 >= 8:
            logger.error(
                f"{llm_model}: minute quota rejected the request {minute_429} times "
                f"in a row, it doesn't fit into TPM. Marking the topic as failed.")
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


def cut(text: str, llm_model, tokens_input: int = 0) -> str|None:
    """One topic = one request. Batch was closed by measurement §0.3: 2 topics in a
    request lose 21% of ideas, the model drops the second message"""
    logger.info(f"Request to LLM from model {llm_model}")

    if tokens_input <= 0:
        raise ValueError(f"{llm_model}: need tokens_input, got {tokens_input}")

    minute_429 = 0
    last_error = None
    config = _make_config()

    i = 0
    while True: # making a request until it goes through, sleeping every 10 fails.
        # Sleep is on EVERY 10th fail, not only on the first one: the topic is still
        # taken, so the same cycle takes it to the api again after waking up
        i += 1
        if i % constants.CUT_FAILS_BEFORE_SLEEP == 0:
            logger.warning(f"{llm_model} worker sleeping {constants.CUT_SLEEP_AFTER_FAILS_SEC // 60} min "
                           f"after {i} failed attempts, last error: {last_error}")
            time.sleep(constants.CUT_SLEEP_AFTER_FAILS_SEC)
            logger.info(f"{llm_model} resume work")

        slot, waited = _tpm_reserve(tokens_input)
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

        if usage: # answer came back inside the same minute, the slot is still in the window
            _tpm_correct(slot, usage.prompt_token_count)

        if finish == types.FinishReason.STOP:
            logger.info(f"[USAGE] {llm_model} in={usage.prompt_token_count} out={usage.candidates_token_count} total={usage.total_token_count}")
            return resp_text

        if finish == types.FinishReason.MAX_TOKENS:
            logger.error(f"Model {llm_model} hit the output ceiling, {usage}")
            raise AnswerTooLong

        # MAX_TOKENS is gone above: it gets its own status and no retries. What
        # is left here is SAFETY, RECITATION and the rest - sending "" makes the
        # topic failed and it goes back to the pool
        logger.error(f"3 Model {llm_model} error {finish}, {usage}")
        return ""
