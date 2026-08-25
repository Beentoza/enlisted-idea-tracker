from pathlib import Path

from pydantic import BaseModel

import constants
from helpers import AI_requests
from helpers.AI_requests import AnswerTooLong


class Idea(BaseModel):
    ideya: str # the idea itself, worded as a patch note line
    citata: str # verbatim quote from the topic, goes to suggestions.anchor


class Cut(BaseModel):
    ideas: list[Idea] # empty list = topic has no requests to devs, it's a legal answer


# _en, not the russian one: constants.CUT_PROMPT_TOKENS is weighed on it and
# measurements §0.3 are taken on it
SYSTEM_INSTRUCTION = (Path(__file__).resolve().parent / "cut_prompt_en.txt").read_text(encoding="utf-8")


def serialize(topic) -> str:
    """Making from dict the same text the measurements were taken on"""
    return f"ЗАГОЛОВОК: {topic['title']}\n\nТЕКСТ:\n{topic['text_clean']}"


def cut(text: str, tokens_input: int = 0) -> str:
    """One topic = one request. Batch was closed by measurement §0.3: 2 topics in a
    request lose 21% of ideas, the model drops the second message"""
    return AI_requests.SLM_request(
        text,
        prompt=SYSTEM_INSTRUCTION,
        schema=Cut, # without a schema Gemma retells the rules out loud and
        # dies in MAX_TOKENS before the first idea - 38 topics of 100 (§0.1)
        prompt_tokens=constants.CUT_PROMPT_TOKENS, # without a batch prompt is 3/4 of the request
        tokens_input=tokens_input,
        timeout_ms=constants.CUT_REQUEST_TIMEOUT_MS,
        max_output_tokens=constants.CUT_TOKENS_OUTPUT, # tight on purpose: 28 of 32
        # broken answers are looping, the ceiling limits the price of a loop
        correct_tpm=True,
    )
