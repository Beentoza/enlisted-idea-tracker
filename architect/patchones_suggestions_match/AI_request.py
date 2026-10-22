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


SYSTEM_INSTRUCTION = (Path(__file__).resolve().parent / "judge_prompt.txt").read_text(encoding="utf-8")


def task_text(suggestion: str, topic_title: str, created_at: str, cand: list[dict]) -> str:
    lines = [f"ПРЕДЛОЖЕНИЕ (тема «{topic_title}», {created_at}):",
             suggestion, "", "ПРАВКИ:"]
    for c in cand:
        lines.append(f"id={c['id']} [{c['type']}] {c['published_at']}")
        lines.append(f"  правка: {c['patchnote']}")
        if c.get("scope"):
            lines.append(f"  объект правки: {c['scope']}")
        lines.append(f"  дословно из патчнота: {c['proof']}")
    return "\n".join(lines)


def _items_of(raw: str) -> list:
    obj = json.JSONDecoder().raw_decode(raw.strip())[0]
    return obj.get("items", []) if isinstance(obj, dict) else []


def ask(text: str) -> list:
    raw = AI_requests.SLM_request(
        text, prompt=SYSTEM_INSTRUCTION, schema=Answer,
        prompt_tokens=constants.JUDGE_PROMPT_TOKENS,
        tokens_input=max(len(text) // 3, 1),
        timeout_ms=constants.JUDGE_REQUEST_TIMEOUT_MS,
        max_output_tokens=constants.JUDGE_TOKENS_OUTPUT,
        correct_tpm=True)
    if not raw:
        raise RuntimeError("SLM_request вернул пусто")
    return _items_of(raw)


def ask_or(text: str) -> list:
    raw = AI_requests.OR_request(
        text, prompt=SYSTEM_INSTRUCTION, schema=Answer,
        timeout_sec=constants.OR_REQUEST_TIMEOUT_SEC,
        max_output_tokens=constants.OR_TOKENS_OUTPUT)
    if not raw:
        raise RuntimeError("OR_request вернул пусто")
    return _items_of(raw)


def ask_nim(text: str) -> list:
    raw = AI_requests.NIM_request(
        text, prompt=SYSTEM_INSTRUCTION, schema=Answer,
        timeout_sec=constants.NIM_REQUEST_TIMEOUT_SEC,
        max_output_tokens=constants.NIM_TOKENS_OUTPUT)
    if not raw:
        raise RuntimeError("NIM_request вернул пусто")
    return _items_of(raw)


def judge(suggestion: str, topic_title: str, created_at: str, cand: list[dict],
          model: str = constants.SLM_MODEL) -> tuple[list, str | None]:
    """Whole candidate list in one request; on failure, one candidate at a time."""
    if model == constants.OR_MODEL:
        try:
            return ask_or(task_text(suggestion, topic_title, created_at, cand)), None
        except Exception as exc:
            return [], f"{type(exc).__name__}: {exc}"
    if model == constants.NIM_MODEL:
        try:
            return ask_nim(task_text(suggestion, topic_title, created_at, cand)), None
        except Exception as exc:
            return [], f"{type(exc).__name__}: {exc}"
    try:
        return ask(task_text(suggestion, topic_title, created_at, cand)), None
    except Exception:
        pass
    items, errors = [], []
    for c in cand:
        try:
            items += ask(task_text(suggestion, topic_title, created_at, [c]))
        except Exception as exc:
            errors.append(f"{type(exc).__name__}: {exc}")
    return items, ("; ".join(errors) if errors else None)
