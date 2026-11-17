from pathlib import Path
from typing import Literal, Optional

from pydantic import BaseModel

import constants
from helpers import AI_requests


class Edit(BaseModel):
    anchor: str
    type: Literal["feature", "balance", "bugfix"]
    scope: str
    change: str
    text: str
    flag: Optional[Literal["vague", "announce"]] = None


class ImageEdit(BaseModel):
    evidence: str
    type: Literal["feature", "balance", "bugfix"]
    scope: str
    change: str
    text: str
    flag: Optional[Literal["vague", "announce"]] = None


class Block(BaseModel):
    id: str
    verdict: Literal["skip", "edit"]
    reason: Optional[str] = None
    edits: Optional[list[Edit]] = None


class Image(BaseModel):
    id: str
    verdict: Literal["decor", "content"]
    desc: str
    edits: Optional[list[ImageEdit]] = None


class Cut(BaseModel):
    blocks: list[Block]
    images: list[Image]


SYSTEM_INSTRUCTION = (Path(__file__).resolve().parent / "patch_prompt_ru.txt").read_text(encoding="utf-8")


def separate(payload: list, lang="ru") -> str:
    """Asking AI for:
    check every paragraph,
    if there's no updates, return skip, and give short reason, why.
    if there's updates, give verdict as edit.
    - to every update set: anchor (quote), type, scope (place: mission, campaign, fraction), change, what got changed, text, edit wrote by AI, flag: announce (will be in future) or vague (no specific name)

    to every image: Desc - description of text from image. setting verdict: if decor - skip, if content, going inside.
    if image verdict - content. Then going inside edits and checks every edit. similar to update, but has evidence instead of anchor - because we can't check for quote
    """
    if lang not in ("ru", "en"):
        raise ValueError(f"Unsupported language: {lang}")
    instruction = SYSTEM_INSTRUCTION
    if lang == "en":
        instruction += ("\n\nFor this English article, write change, text, reason, desc and evidence in English. "
                        "Keep anchor and scope verbatim in the original English. "
                        "Do not translate names or source quotations into Russian. "
                        "These language requirements override Russian-language wording and examples above. "
                        "Keep JSON keys and enum values unchanged.")
    return AI_requests.LLM_request(
        payload,
        prompt=instruction,
        schema=Cut,
        timeout_ms=constants.PATCH_REQUEST_TIMEOUT_MS,
        thinking=True,
    )
