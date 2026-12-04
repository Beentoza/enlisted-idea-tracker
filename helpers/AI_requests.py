import os
import re
import sys
import time
import threading
from collections import deque

import httpx
try:
    import httpx2
except ModuleNotFoundError:
    httpx2 = httpx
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

# Gemma may wrap valid JSON in a markdown fence even with
# response_mime_type="application/json". Without unwrapping json.loads fails and
# a healthy answer looks like a refusal of the model.
_FENCE_HEAD = re.compile(r"^```[a-zA-Z]*\s*")

_tpm_lock = threading.Lock()
_tpm_window: deque[list] = deque() # entries [sent_at (monotonic), input tokens]; expired ones leave from the left


def _tpm_reserve(prompt_tokens: int, tokens_input: int) -> tuple[list, float]:
    """Reserve room for a request in the one-minute input-token window, sleeping until it fits.

    Returns the window entry (for _tpm_correct) and the seconds spent waiting.
    """
    began = time.monotonic()
    cap = constants.SLM_TPM_INPUT * constants.PACE_MARGIN # margin below the key's limit: input is an estimate
    sent = tokens_input + prompt_tokens

    with _tpm_lock: # workers share the window, so they reserve one at a time

        while True:
            now = time.monotonic()
            while _tpm_window and now - _tpm_window[0][0] >= 60:
                _tpm_window.popleft()

            used = sum(tok for _, tok in _tpm_window)

            if used + sent <= cap or not _tpm_window:
                # an empty window means the request alone is heavier than the cap and
                # will never fit, so it is sent anyway and left to catch 429 on its own
                entry = [now, sent]
                _tpm_window.append(entry)
                return entry, time.monotonic() - began

            time.sleep(60 - (now - _tpm_window[0][0])) # until the oldest entry leaves the window


def _tpm_correct(entry: list, actual: int, *, correct: bool) -> None:
    """Replace the estimate with the real input tokens of the answered request.

    It only matters for fast answers: a slow request's entry has already left the
    window. tokens_input is estimated from CHARS_PER_TOKEN and the prompt size is
    a flat guess, so a fast answer would otherwise keep the estimate blocking the
    window instead of the fact.
    """
    age = time.monotonic() - entry[0]
    if age >= 60:
        logger.info(f"{constants.SLM_MODEL} answered in {age:.0f} s, "
                    f"the slot left the minute window, tpm correction skipped")
        return

    if not correct:
        logger.info(f"{constants.SLM_MODEL} answered in {age:.0f} s, estimate "
                    f"{entry[1]} against fact {actual}, the estimate is kept")
        return

    with _tpm_lock:
        entry[1] = actual


_model_rate_lock = threading.Lock()
_model_windows = {}


def _model_reserve(model, prompt_tokens, tokens_input, tpm_input, rpm):
    sent = prompt_tokens + tokens_input
    cap = tpm_input
    if sent > cap:
        raise ValueError(f"{model}: request estimate {sent} exceeds minute budget {cap}")
    while True:
        with _model_rate_lock:
            now = time.monotonic()
            window = _model_windows.setdefault(model, deque())
            while window and now - window[0][0] >= 61:
                window.popleft()
            if len(window) < rpm and sum(tokens for _, tokens in window) + sent <= cap:
                slot = [now, sent]
                window.append(slot)
                return slot
            delay = 61 - (now - window[0][0])
        time.sleep(delay)


def _unfence(response: str) -> str:
    s = response.strip()
    if s.startswith("```"):
        s = _FENCE_HEAD.sub("", s)
    return s.rstrip("`").strip()


def _pause_after_error(error, model: str, minute_429: int) -> int | None:
    """Wait out a failed request or give up, depending on the error.

    Returns the updated count of minute-quota 429s in a row, or None when the
    request should be marked failed. Exits the process with RPD_EXHAUSTED when
    the daily quota is spent; unknown errors are re-raised.
    """
    if isinstance(error, (httpx.HTTPError, httpx2.HTTPError)):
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
        logger.exception(f"{model} unknown API error {error}")
        raise error

    quota_id = None
    for d in error.details["error"]["details"]:
        if d.get("@type", "").endswith("QuotaFailure"):
            quota_id = d["violations"][0]["quotaId"]

    # per-minute quota
    if quota_id in TEMPORARY_ERRORS.values():
        minute_429 += 1
        if minute_429 >= 8:
            logger.error(
                f"{model}: minute quota rejected the request {minute_429} times "
                f"in a row, it doesn't fit into TPM. Marking the request as failed.")
            return None
        logger.warning(f"{model} minute quota expired, waiting 60 sec")
        time.sleep(60)
        logger.info(f"{model} resume work")
        return minute_429

    # daily quota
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
         tokens_input: int = 0, correct_tpm: bool = False,
         tpm_input: int | None = None, rpm: int | None = None) -> str:
    logger.info(f"Request to LLM from model {model}")

    minute_429 = 0
    last_error = None

    i = 0
    fails = 0
    while True: # retry until the request goes through, sleeping after every
        # AI_FAILS_BEFORE_SLEEP failures, not only the first batch: the claim is
        # still held, so the same loop sends the request again after waking up
        i += 1
        if fails == constants.AI_FAILS_BEFORE_SLEEP:
            fails = 0
            logger.warning(f"{model} worker sleeping {constants.AI_SLEEP_AFTER_FAILS_SEC // 60} min "
                           f"after {i - 1} attempts, last error: {last_error}")
            time.sleep(constants.AI_SLEEP_AFTER_FAILS_SEC)
            logger.info(f"{model} resume work")

        slot = None
        if tpm_input is not None:
            slot = _model_reserve(model, prompt_tokens, tokens_input, tpm_input, rpm)
        elif prompt_tokens:
            slot, waited = _tpm_reserve(prompt_tokens, tokens_input)
            if waited > 1:
                logger.info(f"{model} waited for minute window {waited:.0f} s, "
                            f"attempt {i}, input tokens ~{tokens_input}")

        try:
            resp_text, usage, finish = _generate(model, text, config, stream)

        except (httpx.HTTPError, httpx2.HTTPError, errors.APIError) as error:
            last_error = error # only logged before the sleep, nothing depends on it
            if not (isinstance(error, errors.APIError) and error.code in (500, 503, 504)):
                fails += 1
            minute_429 = _pause_after_error(error, model, minute_429)
            if minute_429 is None:
                return ""
            continue

        except Exception as error:
            logger.exception(f"{model} unknown error {error}")
            raise

        if tpm_input is not None and slot is not None and usage:
            with _model_rate_lock:
                slot[1] = usage.prompt_token_count
        elif slot is not None and usage: # _tpm_correct skips a slot that already left the window
            _tpm_correct(slot, usage.prompt_token_count, correct=correct_tpm)

        if resp_text is None:
            return ""

        if finish == types.FinishReason.STOP:
            logger.info(f"[USAGE] {model} in={usage.prompt_token_count} out={usage.candidates_token_count} total={usage.total_token_count}")
            return _unfence(resp_text)

        if finish == types.FinishReason.MAX_TOKENS:
            logger.error(f"Model {model} hit the output ceiling, {usage}")
            raise AnswerTooLong

        # MAX_TOKENS is handled above: it gets its own status and no retries. What
        # is left here is SAFETY, RECITATION and the rest: returning "" marks the
        # request failed and the item goes back to the pool
        logger.error(f"3 Model {model} error {finish}, {usage}")
        return ""


def SLM_request(text: str | list, *, prompt: str, schema: type[BaseModel],
                prompt_tokens: int, tokens_input: int, timeout_ms: int,
                max_output_tokens: int | None = None,
                correct_tpm: bool = False, thinking_level: str | None = None) -> str:
    if tokens_input <= 0:
        raise ValueError(f"{constants.SLM_MODEL}: need tokens_input, got {tokens_input}")
    if prompt_tokens <= 0:
        raise ValueError(f"{constants.SLM_MODEL}: need prompt_tokens, got {prompt_tokens}")

    config = types.GenerateContentConfig(
        system_instruction=prompt,
        temperature=0,
        response_mime_type="application/json",
        response_schema=schema,
        max_output_tokens=max_output_tokens,
        http_options=types.HttpOptions(timeout=timeout_ms),
    )
    if thinking_level is not None:
        config.thinking_config = types.ThinkingConfig(thinking_level=thinking_level)
    return _run(text, model=constants.SLM_MODEL, config=config, stream=True,
                prompt_tokens=prompt_tokens, tokens_input=tokens_input,
                correct_tpm=correct_tpm)


def LLM_request(text: str | list, *, prompt: str | list, schema: type[BaseModel], timeout_ms: int,
                max_output_tokens: int | None = None, thinking: bool = False,
                stream: bool = False, prompt_tokens: int = 0, tokens_input: int = 0,
                tpm_input: int | None = None, rpm: int | None = None) -> str:
    config = types.GenerateContentConfig(
        system_instruction=prompt,
        temperature=0,
        response_mime_type="application/json",
        response_schema=schema,
        max_output_tokens=max_output_tokens,
        thinking_config=None if thinking else types.ThinkingConfig(thinking_budget=0),
        http_options=types.HttpOptions(timeout=timeout_ms),
    )
    return _run(text, model=constants.LLM_MODEL, config=config, stream=stream,
                prompt_tokens=prompt_tokens, tokens_input=tokens_input,
                tpm_input=tpm_input, rpm=rpm)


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
                max_output_tokens: int | None = None, temperature: float = 0,
                retry_incomplete: bool = True) -> str:
    model = constants.NIM_MODEL
    body = {
        "model": model,
        "temperature": temperature,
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
                if not retry_incomplete:
                    response.raise_for_status()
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
            if not retry_incomplete:
                logger.warning(f"{model} incomplete answer ({last_error})")
                return ""
            logger.warning(f"{model} empty answer ({last_error}), waiting 20 sec")
            time.sleep(20)
            continue

        reasoning = (usage.get("completion_tokens_details") or {}).get("reasoning_tokens")
        logger.info(f"[USAGE] {model} in={usage.get('prompt_tokens')} out={usage.get('completion_tokens')} "
                    f"reasoning={reasoning} total={usage.get('total_tokens')}")
        return _unfence(content)
