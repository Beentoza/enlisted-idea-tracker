import io
import re
from pathlib import Path

import httpx
from google.genai import types
from PIL import Image
from pydantic import BaseModel

import constants
from helpers import AI_requests
from helpers.logger import internal_logger as logger
from get_data.forum.post_parse import marked_cooked


class Idea(BaseModel):
    ideya: str # the idea itself, worded as a patch note line
    citata: str # verbatim quote from the topic, goes to suggestions.anchor


class Cut(BaseModel):
    ideas: list[Idea] # empty list = topic has no requests to devs, it's a legal answer


# _en, not the russian one: constants.CUT_PROMPT_TOKENS is weighed on it and
# the cut was tuned on it
SYSTEM_INSTRUCTION = (Path(__file__).resolve().parent / "cut_prompt_en.txt").read_text(encoding="utf-8")
SYSTEM_INSTRUCTION_EN = (Path(__file__).resolve().parent / "cut_prompt_en_p05.txt").read_text(encoding="utf-8")
SYSTEM_INSTRUCTIONS = {"ru": SYSTEM_INSTRUCTION, "en": SYSTEM_INSTRUCTION_EN}
PROMPT_TOKENS_BY_FORUM = {"ru": constants.CUT_PROMPT_TOKENS, "en": 2100}


_MARKER = re.compile(r"(\[img\d+\])")
_MARKER_NUM = re.compile(r"\[img(\d+)\]")


def _image(url: str) -> types.Part | None:
    try:
        response = httpx.get(url, timeout=constants.CUT_IMAGE_TIMEOUT_SEC, follow_redirects=True)
        response.raise_for_status()
        with Image.open(io.BytesIO(response.content)) as source:
            image = source.convert("RGB")
        image.thumbnail((constants.CUT_IMAGE_MAX_SIDE, constants.CUT_IMAGE_MAX_SIDE))
        buffer = io.BytesIO()
        image.save(buffer, "JPEG", quality=constants.CUT_IMAGE_QUALITY)
        return types.Part.from_bytes(data=buffer.getvalue(), mime_type="image/jpeg")
    except (httpx.HTTPError, OSError, ValueError, Image.DecompressionBombError) as error:
        logger.warning(f"image skipped {url}: {error}")
        return None


def serialize(topic) -> str | list[types.Part]:
    """Making from dict the same text format the prompt was tuned on"""
    head = f"ЗАГОЛОВОК: {topic['title']}\n\nТЕКСТ:\n"
    forum = topic.get("forum", "ru")
    if forum == "en":
        head = f"Title: {topic['title']}\n\nFirst post:\n"
    text, images = marked_cooked(topic["cooked"], forum=forum)
    if not images:
        if forum == "en":
            return head + (text or "")
        return head + (topic["text_clean"] or "")

    parts = [types.Part.from_text(text=head)]
    for chunk in _MARKER.split(text):
        if not chunk:
            continue
        parts.append(types.Part.from_text(text=chunk))
        marker = _MARKER_NUM.fullmatch(chunk)
        if marker:
            image = _image(images[int(marker.group(1)) - 1])
            if image:
                parts.append(image)
    return parts


def cut(text: str | list[types.Part], tokens_input: int = 0, *, forum: str = "ru") -> str:
    """One topic = one request. No batching: with several topics in a request
    the model loses ideas from every topic after the first"""
    if forum == "en":
        parts = [types.Part.from_text(text=SYSTEM_INSTRUCTIONS[forum] + "\n\n<post>\n")]
        parts.extend([types.Part.from_text(text=text)] if isinstance(text, str) else text)
        parts.append(types.Part.from_text(text="\n</post>"))
        text = parts
    return AI_requests.SLM_request(
        text,
        prompt="Extract developer requests and return the required JSON." if forum == "en" else SYSTEM_INSTRUCTIONS[forum],
        schema=Cut, # without a schema Gemma retells the rules out loud and
        # dies in MAX_TOKENS before the first idea
        prompt_tokens=PROMPT_TOKENS_BY_FORUM[forum], # without a batch the prompt is most of the request
        tokens_input=tokens_input,
        timeout_ms=constants.CUT_REQUEST_TIMEOUT_MS,
        max_output_tokens=constants.CUT_TOKENS_OUTPUT, # tight on purpose: most
        # broken answers are looping, the ceiling limits the price of a loop
        correct_tpm=True,
        thinking_level="high" if forum == "en" else None,
    )
