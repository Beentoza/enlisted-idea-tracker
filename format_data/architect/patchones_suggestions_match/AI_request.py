import json
from pathlib import Path
from typing import Literal

from pydantic import BaseModel

import constants
from helpers import AI_requests


class One(BaseModel):
    id: str
    scope: Literal["правка_частный_случай_просьбы",
                   "правка_общая_просьба_частная", "вровень"]
    why: str
    verdict: Literal["done", "near", "same", "no"]


class Answer(BaseModel):
    items: list[One]


def get_system_instruction(lang):
    return (Path(__file__).resolve().parent / f"judge_prompt_{lang}.txt").read_text(encoding="utf-8")


system_prompt = {
    "ru":
        {
            "suggestion": "ПРЕДЛОЖЕНИЕ",
            "patchnote": "правка",
            "patchnotes": "ПРАВКИ"
        },
    "en":
        {
            "suggestion": "SUGGESTION",
            "patchnote": "patchnote",
            "patchnotes": "PATCHNOTES"
        }
}

def task_text(suggestion: str, created_at: str, cand: list[dict], lang) -> str:
    lines = [f"{system_prompt[lang]['suggestion']} ({created_at}):",
             suggestion, "", f"{system_prompt[lang]['patchnotes']}:"]
    for c in cand:
        lines.append(f"id={c['id']} [{c['type']}] {c['published_at']}")
        lines.append(f"  {system_prompt[lang]['patchnote']}: {c['patchnote']}")
    return "\n".join(lines)


def _items_of(raw: str) -> list:
    obj = json.JSONDecoder().raw_decode(raw.strip())[0]
    return obj.get("items", []) if isinstance(obj, dict) else []


def ask_or(text: str, lang) -> list:
    raw = AI_requests.OR_request(
        text, prompt=get_system_instruction(lang), schema=Answer,
        timeout_sec=constants.OR_REQUEST_TIMEOUT_SEC,
        max_output_tokens=constants.OR_TOKENS_OUTPUT)
    if not raw:
        raise RuntimeError("OR_request return nothing")
    return _items_of(raw)


def ask_nim(text: str, lang) -> list:
    raw = AI_requests.NIM_request(
        text, prompt=get_system_instruction(lang), schema=Answer,
        timeout_sec=constants.NIM_REQUEST_TIMEOUT_SEC,
        max_output_tokens=constants.NIM_TOKENS_OUTPUT)
    if not raw:
        raise RuntimeError("NIM_request return nothing")
    return _items_of(raw)


def judge(suggestion: str, created_at: str, cand: list[dict],
          model: str, lang: str) -> tuple[list, str | None]:
    """Whole candidate list in one request."""
    ask = {constants.OR_MODEL: ask_or, constants.NIM_MODEL: ask_nim}[model]
    try:
        return ask(task_text(suggestion, created_at, cand, lang), lang), None
    except Exception as exc:
        return [], f"{type(exc).__name__}: {exc}"
