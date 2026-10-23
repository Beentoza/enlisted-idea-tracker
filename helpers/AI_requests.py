import os
import re
import sys
import time
import threading
from collections import deque

import httpx
from dotenv import load_dotenv
from google import genai
from google.genai import types, errors
from pydantic import BaseModel

import constants
from helpers.logger import internal_logger as logger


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


load_dotenv()
_LLM_PROXY = os.getenv("LLM_PROXY") or None
client = genai.Client(
    api_key=os.getenv("GOOGLE_API_KEY"),
    http_options=types.HttpOptions(
        client_args={"proxy": _LLM_PROXY},
        async_client_args={"proxy": _LLM_PROXY},
    ),
)

# Gemma sends valid JSON wrapped in a markdown fence even with
# response_mime_type="application/json". Without unwrapping json.loads falls and
# healthy topics look like a refusal of the model - that's how 30 topics of 100
# were lost in the probe (§0.1)
_FENCE_HEAD = re.compile(r"^```[a-zA-Z]*\s*")

_tpm_lock = threading.Lock()
_tpm_window: deque[list] = deque() # deque works faster than usual list for deleting first elements ([[X,Y], [Z,W] ....])
# [Time when was created, tokens_count]


def _tpm_reserve(prompt_tokens: int, tokens_input: int) -> tuple[list, float]:
    """Taking a place in minute window for request with weight of input_tokens"""
    began = time.monotonic() # better that time.time for intervals
    cap = constants.SLM_TPM_INPUT * constants.PACE_MARGIN # sometimes we has less input tokens then 16k, so we dividing it
    sent = tokens_input + prompt_tokens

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


def _tpm_correct(entry: list, actual: int, *, correct: bool) -> None:
    """Replacing the estimate with the real input tokens of the answered request.

    In annotation this one is dead: SLM answers 200 seconds and its entry leaves
    the window before the correction can matter. Here Gemma answers in 3-20
    seconds, so the entry is still inside the minute and the estimate blocks the
    window instead of the fact. tokens_input is counted by CHARS_PER_TOKEN and
    misses by 4% (§0.3), the prompt tax is a flat guess — both are corrected here
    at once.
    """
    age = time.monotonic() - entry[0]
    if age >= 60:
        logger.info(f"{constants.SLM_MODEL} answered in {age:.0f} c, "
                    f"the slot left the minute window, tpm correction skipped")
        return

    if not correct:
        logger.info(f"{constants.SLM_MODEL} answered in {age:.0f} c, estimate "
                    f"{entry[1]} against fact {actual}, the estimate is kept")
        return

    with _tpm_lock:
        entry[1] = actual


def _unfence(response: str) -> str:
    s = response.strip()
    if s.startswith("```"):
        s = _FENCE_HEAD.sub("", s)
    return s.rstrip("`").strip()


def _pause_after_error(error, model: str, minute_429: int) -> int | None:
    """Identify error"""
    if isinstance(error, httpx.HTTPError):
        logger.warning(f"{model} http error, waiting 20 sec {error}")
        time.sleep(20)
        logger.info(f"{model} resume work")
        return minute_429

    if error.code in (500, 503, 504):
        logger.warning(f"{model} API error, waiting 20 sec {error}")
        time.sleep(20)
        logger.info(f"{model} resume work")
        return minute_429

    if error.code != 429:
        logger.exception(f"{model} UNKOWN API error {error}")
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
                f"{model}: minute quota rejected the request {minute_429} times "
                f"in a row, it doesn't fit into TPM. Marking the request as failed.")
            return None
        logger.warning(f"{model} minute quota expired, waiting 60 sec")
        time.sleep(60)
        logger.info(f"{model} resume work")
        return minute_429

    # daily quote
    if quota_id in FULL_ERRORS.values():
        logger.warning(f"{model} daily quota expired, exit code {RPD_EXHAUSTED}")
        sys.exit(RPD_EXHAUSTED)

    logger.exception(f"{model} 429 error but quota_id not in anything {quota_id}")
    raise error


def _generate(model: str, text: str | list, config, stream: bool):
    if stream:
        chunks, usage, finish = [], None, None

        for ch in client.models.generate_content_stream(model=model, contents=text, config=config):
            if ch.text:
                chunks.append(ch.text)
            if ch.usage_metadata:
                usage = ch.usage_metadata
            if ch.candidates and ch.candidates[0].finish_reason:
                finish = ch.candidates[0].finish_reason
        return "".join(chunks), usage, finish

    response = client.models.generate_content(model=model, contents=text, config=config)
    if not response.candidates:
        reason = getattr(response.prompt_feedback, "block_reason", None)
        logger.error(f"{model} content denied ({reason})")
        return None, response.usage_metadata, None
    return response.text, response.usage_metadata, response.candidates[0].finish_reason


def _run(text: str | list, *, model: str, config, stream: bool, prompt_tokens: int = 0,
         tokens_input: int = 0, correct_tpm: bool = False) -> str:
    logger.info(f"Request to LLM from model {model}")

    minute_429 = 0
    last_error = None

    i = 0
    fails = 0
    while True: # making a request until it goes through, sleeping every 10 fails.
        # Sleep is on EVERY 10th fail, not only on the first one: the cell is still
        # taken, so the same cycle takes it to the api again after waking up
        i += 1
        if fails == constants.AI_FAILS_BEFORE_SLEEP:
            fails = 0
            logger.warning(f"{model} worker sleeping {constants.AI_SLEEP_AFTER_FAILS_SEC // 60} min "
                           f"after {i - 1} attempts, last error: {last_error}")
            time.sleep(constants.AI_SLEEP_AFTER_FAILS_SEC)
            logger.info(f"{model} resume work")

        slot = None
        if prompt_tokens:
            slot, waited = _tpm_reserve(prompt_tokens, tokens_input)
            if waited > 1:
                logger.info(f"{model} waited for minute window {waited:.0f} c, "
                            f"attempt {i}, input tokens ~{tokens_input}")

        try:
            resp_text, usage, finish = _generate(model, text, config, stream)

        except (httpx.HTTPError, errors.APIError) as error:
            last_error = error # only for the log of the sleep, nothing decides on it
            if not (isinstance(error, errors.APIError) and error.code in (500, 503, 504)):
                fails += 1
            minute_429 = _pause_after_error(error, model, minute_429)
            if minute_429 is None:
                return ""
            continue

        except Exception as error:
            logger.exception(f"{model} UNKOWN error {error}")
            raise

        if slot is not None and usage: # answer came back inside the same minute, the slot is still in the window
            _tpm_correct(slot, usage.prompt_token_count, correct=correct_tpm)

        if resp_text is None:
            return ""

        if finish == types.FinishReason.STOP:
            logger.info(f"[USAGE] {model} in={usage.prompt_token_count} out={usage.candidates_token_count} total={usage.total_token_count}")
            return _unfence(resp_text)

        if finish == types.FinishReason.MAX_TOKENS:
            logger.error(f"Model {model} hit the output ceiling, {usage}")
            raise AnswerTooLong

        # MAX_TOKENS is gone above: it gets its own status and no retries. What
        # is left here is SAFETY, RECITATION and the rest - sending "" makes the
        # topic failed and it goes back to the pool
        logger.error(f"3 Model {model} error {finish}, {usage}")
        return ""


def SLM_request(text: str | list, *, prompt: str, schema: type[BaseModel],
                prompt_tokens: int, tokens_input: int, timeout_ms: int,
                max_output_tokens: int | None = None,
                correct_tpm: bool = False) -> str:
    if tokens_input <= 0:
        raise ValueError(f"{constants.SLM_MODEL}: need tokens_input, got {tokens_input}")
    if prompt_tokens <= 0:
        raise ValueError(f"{constants.SLM_MODEL}: need prompt_tokens, got {prompt_tokens}")

    config = types.GenerateContentConfig(
        system_instruction=prompt,
        temperature=0,
        response_mime_type="application/json", # making so model will answer in json format
        response_schema=schema, # making model to take OUR model of json will look
        max_output_tokens=max_output_tokens,
        http_options=types.HttpOptions(timeout=timeout_ms),
    )
    return _run(text, model=constants.SLM_MODEL, config=config, stream=True,
                prompt_tokens=prompt_tokens, tokens_input=tokens_input,
                correct_tpm=correct_tpm)


def LLM_request(text: str | list, *, prompt: str | list, schema: type[BaseModel], timeout_ms: int,
                max_output_tokens: int | None = None, thinking: bool = False) -> str:
    config = types.GenerateContentConfig(
        system_instruction=prompt,
        temperature=0,
        response_mime_type="application/json", # making so model will answer in json format
        response_schema=schema, # making model to take OUR model of json
        max_output_tokens=max_output_tokens,
        thinking_config=None if thinking else types.ThinkingConfig(thinking_budget=0),
        http_options=types.HttpOptions(timeout=timeout_ms),
    )
    return _run(text, model=constants.LLM_MODEL, config=config, stream=False)


OR_URL = "https://openrouter.ai/api/v1/chat/completions"
OR_UNAVAILABLE = 5
_OR_KEY = os.getenv("OPENROUTER_API_KEY")


def _or_error(answer: dict) -> tuple[int | None, str]:
    error = answer.get("error") or {}
    meta = error.get("metadata") or {}
    return error.get("code"), f"{error.get('message') or ''} {meta.get('raw') or ''}".strip()


def OR_request(text: str, *, prompt: str, schema: type[BaseModel], timeout_sec: int,
               max_output_tokens: int | None = None) -> str:
    model = constants.OR_MODEL
    body = {
        "model": model,
        "temperature": 0,
        "max_tokens": max_output_tokens,
        "messages": [{"role": "system", "content": prompt},
                     {"role": "user", "content": text}],
        "response_format": {"type": "json_schema",
                            "json_schema": {"name": schema.__name__, "strict": True,
                                            "schema": schema.model_json_schema()}},
    }
    logger.info(f"Request to LLM from model {model}")

    began = time.monotonic()
    last_error = None
    while True:
        if time.monotonic() - began > constants.OR_RETRY_BUDGET_SEC:
            logger.error(f"{model} no answer for {constants.OR_RETRY_BUDGET_SEC // 60} min, "
                         f"exit code {OR_UNAVAILABLE}, last error: {last_error}")
            sys.exit(OR_UNAVAILABLE)

        try:
            response = httpx.post(OR_URL, json=body, headers={"Authorization": f"Bearer {_OR_KEY}"},
                                  proxy=_LLM_PROXY, timeout=timeout_sec)
            answer = response.json()
        except (httpx.HTTPError, ValueError) as error:
            last_error = error
            logger.warning(f"{model} http error, waiting 20 sec {error}")
            time.sleep(20)
            continue

        if "error" in answer:
            code, message = _or_error(answer)
            last_error = f"{code} {message[:200]}"
            if code == 429 and "per-day" in message:
                logger.warning(f"{model} daily free requests expired, exit code {RPD_EXHAUSTED}")
                sys.exit(RPD_EXHAUSTED)
            if code in (401, 402, 403):
                logger.error(f"{model} key rejected, exit code {OR_UNAVAILABLE}: {last_error}")
                sys.exit(OR_UNAVAILABLE)
            if code == 400:
                logger.error(f"{model} bad request {last_error}")
                return ""
            pause = 60 if code == 429 else 20
            logger.warning(f"{model} API error, waiting {pause} sec {last_error}")
            time.sleep(pause)
            continue

        choice = (answer.get("choices") or [{}])[0]
        content = (choice.get("message") or {}).get("content") or ""
        finish = choice.get("finish_reason")
        usage = answer.get("usage") or {}

        if finish == "length":
            logger.error(f"Model {model} hit the output ceiling, {usage}")
            raise AnswerTooLong

        if finish == "content_filter":
            logger.error(f"{model} content denied, {usage}")
            return ""

        if finish != "stop" or not content:
            last_error = f"finish {finish}, {len(content)} chars"
            logger.warning(f"{model} empty answer ({last_error}), waiting 20 sec")
            time.sleep(20)
            continue

        reasoning = (usage.get("completion_tokens_details") or {}).get("reasoning_tokens")
        logger.info(f"[USAGE] {model} in={usage.get('prompt_tokens')} out={usage.get('completion_tokens')} "
                    f"reasoning={reasoning} total={usage.get('total_tokens')}")
        return _unfence(content)


NIM_URL = "https://integrate.api.nvidia.com/v1/chat/completions"
_NIM_KEY = os.getenv("NVIDIA_API_KEY")


def NIM_request(text: str, *, prompt: str, schema: type[BaseModel], timeout_sec: int,
                max_output_tokens: int | None = None) -> str:
    model = constants.NIM_MODEL
    body = {
        "model": model,
        "temperature": 0,
        "max_tokens": max_output_tokens,
        "messages": [{"role": "system", "content": prompt},
                     {"role": "user", "content": text}],
        "response_format": {"type": "json_schema",
                            "json_schema": {"name": schema.__name__, "strict": True,
                                            "schema": schema.model_json_schema()}},
    }
    logger.info(f"Request to LLM from model {model}")

    began = time.monotonic()
    last_error = None
    while True:
        if time.monotonic() - began > constants.NIM_RETRY_BUDGET_SEC:
            logger.error(f"{model} no answer for {constants.NIM_RETRY_BUDGET_SEC // 60} min, "
                         f"exit code {OR_UNAVAILABLE}, last error: {last_error}")
            sys.exit(OR_UNAVAILABLE)

        try:
            response = httpx.post(NIM_URL, json=body, headers={"Authorization": f"Bearer {_NIM_KEY}"},
                                  proxy=_LLM_PROXY, timeout=timeout_sec)
        except httpx.HTTPError as error:
            last_error = error
            logger.warning(f"{model} http error, waiting 20 sec {error}")
            time.sleep(20)
            continue

        code = response.status_code
        if code != 200:
            last_error = f"{code} {response.text[:200]}"
            if code in (401, 403, 404, 451):
                logger.error(f"{model} unavailable, exit code {OR_UNAVAILABLE}: {last_error}")
                sys.exit(OR_UNAVAILABLE)
            if code == 400:
                logger.error(f"{model} bad request {last_error}")
                return ""
            pause = 60 if code == 429 else 20
            logger.warning(f"{model} API error, waiting {pause} sec {last_error}")
            time.sleep(pause)
            continue

        try:
            answer = response.json()
        except ValueError as error:
            last_error = error
            logger.warning(f"{model} broken response body, waiting 20 sec {error}")
            time.sleep(20)
            continue

        choice = (answer.get("choices") or [{}])[0]
        content = (choice.get("message") or {}).get("content") or ""
        finish = choice.get("finish_reason")
        usage = answer.get("usage") or {}

        if finish == "length":
            logger.error(f"Model {model} hit the output ceiling, {usage}")
            raise AnswerTooLong

        if finish == "content_filter":
            logger.error(f"{model} content denied, {usage}")
            return ""

        if finish != "stop" or not content:
            last_error = f"finish {finish}, {len(content)} chars"
            logger.warning(f"{model} empty answer ({last_error}), waiting 20 sec")
            time.sleep(20)
            continue

        reasoning = (usage.get("completion_tokens_details") or {}).get("reasoning_tokens")
        logger.info(f"[USAGE] {model} in={usage.get('prompt_tokens')} out={usage.get('completion_tokens')} "
                    f"reasoning={reasoning} total={usage.get('total_tokens')}")
        return _unfence(content)
