import time
from helpers.logger import internal_logger as logger
from google import genai
import os
import re
import json
from typing import Literal
from dotenv import load_dotenv
from google.genai import types, errors
from pydantic import BaseModel, Field
from LLM_posts.prompt import batch_prompt
import httpx


Tone = Literal[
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
    'req_per_day': 'GenerateContentRequestsPerModelPerDay-FreeTier',  # суффикс по паттерну free-tier, НЕ проверен на живом RPD — сверить
}


# none <=> theme == 0 (правило в промпте; схемой не выразить)
Fit = Literal["core", "related", "none"]


class ThemeItem(BaseModel):
    id: int                                # 1..N, локально для ячейки; 0 не бывает
    name: str


class PostTone(BaseModel):
    post_id: int
    tone: Tone
    theme: int                             # 0 = ни к одной теме ячейки
    fit: Fit

class Cell(BaseModel):
    cell_id: int
    # порядок полей = порядок генерации: темы -> summary -> посты со ссылками на темы
    themes: list[ThemeItem] = Field(min_length=1, max_length=8)
    summary: str
    posts: list[PostTone]

class BatchSummary(BaseModel):
    cells: list[Cell]          # список ячеек из слоя 2


load_dotenv()
_LLM_PROXY = os.getenv("LLM_PROXY") or None
_http_options = (
    types.HttpOptions(
        client_args={"proxy": _LLM_PROXY},
        async_client_args={"proxy": _LLM_PROXY},
    )
)

client = genai.Client(api_key=os.getenv("GOOGLE_API_KEY"), http_options=_http_options)





SYSTEM_INSTRUCTION = batch_prompt


def serialize(cells) -> str:
    """cells -> текст запроса для модели.

    На каждую ячейку — строка-маркер `===== CELL <cell_id> =====`, под ней
    каждый пост своей строкой `[<post_id>] <text>`. Всё склеено через \\n.

    ВАЖНО: маркер обязан байт-в-байт совпадать с тем, что описан в промпте, —
    по нему модель находит границы ячеек.
    """
    lines = []
    for cell in cells:
        lines.append(f"===== CELL {cell['cell_id']} =====")
        for post in cell["posts"]:
            # схлопываем переносы внутри поста: один пост = одна строка.
            # `or ""` — страховка от NULL text_clean из БД.
            text = " ".join((post["text"] or "").split())
            lines.append(f"[{post['post_id']}] {text}")
    return "\n".join(lines)


def compress(text: str, llm_model) -> str:
    logger.info(f"Request to LLM from model {llm_model}")
    for i in range(10):
        config_kwargs = dict(
            system_instruction=SYSTEM_INSTRUCTION,
            temperature=0,
            response_mime_type="application/json", # делаем так, чтобы модель отвечла в формате json
            response_schema=BatchSummary, # заставляем модель иметь конкретную форму json
        )
        # Gemma не поддерживает thinking_config (400 INVALID_ARGUMENT); у Gemini им гасим thinking
        if "gemma" not in llm_model:
            config_kwargs["thinking_config"] = types.ThinkingConfig(thinking_budget=0)
        config = types.GenerateContentConfig(**config_kwargs)
        try:
            if "gemma" in llm_model:
                # Гемма на free-tier медленная (~35 ток/с); не-стрим коннект висит без байтов
                # минуты и его рвёт промежуточный узел (Server disconnected / SSL EOF).
                # Стрим гонит байты непрерывно -> обрывов нет. См. замер stream_test.
                parts, usage, finish = [], None, None
                for ch in client.models.generate_content_stream(model=llm_model, contents=text, config=config):
                    if ch.text:
                        parts.append(ch.text)
                    if ch.usage_metadata:
                        usage = ch.usage_metadata
                    if ch.candidates and ch.candidates[0].finish_reason:
                        finish = ch.candidates[0].finish_reason
                resp_text = "".join(parts)
            else:
                response = client.models.generate_content(
                    model=llm_model,
                    contents=text,
                    config=config,
                )
                resp_text = response.text
                usage = response.usage_metadata
                finish = response.candidates[0].finish_reason

        except httpx.HTTPError as error:
            logger.warning(f"{llm_model} http error, waiting 20 sec {error}")
            time.sleep(20)
            logger.info(f"{llm_model} resume work")
            continue

        except errors.APIError as error:
            if 500 == error.code or 503 == error.code or 504 == error.code:
                logger.warning(f"{llm_model} API error, waiting 20 sec {error}")
                time.sleep(20)
                logger.info(f"{llm_model} resume work")
                continue



            if error.code == 429:
                quota_id = None
                for d in error.details["error"]["details"]:
                    if d.get("@type", "").endswith("QuotaFailure"):
                        quota_id = d["violations"][0]["quotaId"]
                if quota_id in TEMPORARY_ERRORS.values():
                    logger.warning(f"{llm_model} minute quota expired, waiting 60 sec")
                    time.sleep(60)
                    logger.info(f"{llm_model} resume work")
                    continue
                if quota_id in FULL_ERRORS.values():
                    logger.warning(f"{llm_model} daily quota expired")
                    time.sleep(60*60*6) # у гугла нигде не прописано время, когда снимаются промежутки - лучше потерять пару часов, чем весь день
                    logger.info(f"{llm_model} resume work")
                    continue
                else:
                    logger.exception(f"{llm_model} 429 error but quota_id not in anything {quota_id}")
                    raise

            else:
                logger.exception(f"{llm_model} UNKOWN API error {error}")
                raise





        except Exception as error:
            logger.exception(f"{llm_model} UNKOWN error {error}")
            raise


        if finish == types.FinishReason.STOP:
            logger.info(f"[USAGE] {llm_model} in={usage.prompt_token_count} out={usage.candidates_token_count} total={usage.total_token_count}")
            return resp_text
        logger.error(f"3 Model {llm_model} error {finish}, {usage}")
        raise RuntimeError(f"{llm_model} bad finish_reason {finish}")
    raise RuntimeError(f"{llm_model} 10 attempts to contact with AI are unsuccessful")





def format_answer(response):

    try:
        parsed = json.loads(response)
    except json.JSONDecodeError:
        return None  # ← validate увидит None и забракует ячейку
    return parsed["cells"]

def validate(cells, parsed):

    if len(cells) != len(parsed):
        return False

    for cell_num in range(len(cells)): # раз длина одинакова, то проблем быть не должны
        list_post_ids1, list_post_ids2 = [], [] # знаю, эта программа ломается если он перепутал местами иъ
        if len(cells[cell_num]['posts']) != len(parsed[cell_num]['posts']):
            return False
        for post_num in range(len(cells[cell_num]['posts'])):
            list_post_ids1.append(cells[cell_num]['posts'][post_num]['post_id'])
        for post_num in range(len(parsed[cell_num]['posts'])):
            list_post_ids2.append(parsed[cell_num]['posts'][post_num]['post_id'])

        if sorted(list_post_ids1) != sorted(list_post_ids2):
            return False
    return True


def partition_cells(cells, parsed):
    """
     TODO изменить работу функции
     Она будет возвращать стабильные посты
      или если различие больше 6% (что 6%) - браковать
     """

    """Разбирает ответ модели по ячейкам: какие вернулись целыми, какие — в добор.

    cells  — что ОТПРАВИЛИ: [{'cell_id': int, 'posts': [{'post_id', 'text'}]}]
    parsed — что ВЕРНУЛОСЬ (из format_answer):
             [{'cell_id': int, 'themes', 'summary', 'posts': [{'post_id', 'tone'}]}]

    Возвращает (ok, bad):
      ok  — список ОТВЕТНЫХ ячеек (из parsed), пришедших ПОЛНЫМИ: тот же набор
            post_id, что отправили, без выдуманных и без дублей. Их пишем в БД.
      bad — список ОТПРАВЛЕННЫХ ячеек (из cells), которых не вернулось вовсе
            ИЛИ вернулось с недобором/выдумкой. Их добираем поодиночке.

    Матчим по cell_id, НЕ по позиции: при залипании модель роняет ячейки целиком,
    позиции съезжают, и позиционное сравнение сломалось бы именно на сбое.
    """
    by_id = {}
    for pc in parsed:
        # если модель вернула один cell_id дважды (склейка/дубль) — не доверяем,
        by_id.setdefault(pc.get("cell_id"), pc)

    ok, bad = [], []
    for cell in cells:
        sent_ids = {p["post_id"] for p in cell["posts"]}
        if not sent_ids:
            logger.warning(f"cell {cell.get('cell_id')} без постов — пропускаю")
            continue
        got = by_id.get(cell["cell_id"])
        if got is None:
            bad.append(cell)                       # ячейка не вернулась вообще
            continue
        got_posts = got.get("posts", [])
        got_ids = {p["post_id"] for p in got_posts}
        if got_ids == sent_ids and len(got_posts) == len(sent_ids):


            ok.append(got)                         # пришла целой — принимаем ответную
        else:
            got_valid_ids = sent_ids & got_ids # берем только те посты, которые есть в обоих списках

            forgotten = sent_ids - got_valid_ids

            percents = len(forgotten)/ len(sent_ids) * 100
            if percents >= 6: # потерял больше 6% постов - выкидываем в плохие ячейки
                logger.warning(f"Got {percents} lose")
                bad.append(cell)
            else:
                seen = set()
                valid_posts = []
                for p in got_posts:
                    pid = p["post_id"]
                    if pid in got_valid_ids and pid not in seen:
                        seen.add(pid)
                        valid_posts.append(p)
                got["posts"] = valid_posts
                ok.append(got)







    return ok, bad




# ======================= OpenRouter-полоса (та же Gemma, отдельная забитая квота) =======================
# OpenAI-совместимый HTTP, НЕ google-genai. Отдельный путь, чтобы не трогать рабочий
# gemini/gemma-код. Ключ .env->AI_KEY. Прокси НЕ нужен (OpenRouter доступен напрямую).
_OPENROUTER_URL = "https://openrouter.ai/api/v1/chat/completions"
_OPENROUTER_KEY = os.getenv("AI_KEY")


def _extract_json(content: str):
    """Вырезаем сбалансированный JSON-объект из ответа (срезаем markdown-заборы)."""
    s = (content or "").strip()
    s = re.sub(r"^```(?:json)?", "", s).strip()
    s = re.sub(r"```$", "", s).strip()
    start = s.find("{")
    if start < 0:
        return None
    depth = 0
    for i in range(start, len(s)):
        if s[i] == "{":
            depth += 1
        elif s[i] == "}":
            depth -= 1
            if depth == 0:
                try:
                    return json.loads(s[start:i + 1])
                except json.JSONDecodeError:
                    return None
    return None  # не закрылось (finish=length / обрыв) -> None -> ретрай


def _normalize_cells(parsed):
    """Свободные модели OpenRouter (nemotron/gemma) отдают posts в РАЗНЫХ формах.
    Приводим ЛЮБУЮ к списку [{'post_id':int,'tone':str}], как ждёт пайплайн
    (validate/partition). Замер nemotron 07-23: обычно словарь {post_id: tone},
    но изредка та же ячейка приходит списком -> раньше это ловило KeyError в partition.
    Всё, что не мапится в (int post_id, tone), молча выкидываем — partition пометит
    ячейку недобором и она уйдёт в соло-добор, но не уронит прогон исключением."""
    for cell in parsed.get("cells", []):
        posts = cell.get("posts")
        norm = []
        if isinstance(posts, dict):                       # {"123": "neutral"}
            for pid, tone in posts.items():
                try:
                    norm.append({"post_id": int(pid), "tone": str(tone)})
                except (TypeError, ValueError):
                    continue
        elif isinstance(posts, list):
            for it in posts:
                if isinstance(it, dict):
                    pid = it.get("post_id", it.get("id", it.get("pid")))
                    tone = it.get("tone", it.get("label", it.get("sentiment")))
                    if pid is not None and tone is not None:
                        try:
                            norm.append({"post_id": int(pid), "tone": str(tone)})
                            continue
                        except (TypeError, ValueError):
                            pass
                    if len(it) == 1:                       # [{"123": "neutral"}]
                        (k, v), = it.items()
                        try:
                            norm.append({"post_id": int(k), "tone": str(v)})
                        except (TypeError, ValueError):
                            pass
                elif isinstance(it, (list, tuple)) and len(it) == 2:  # [123, "neutral"]
                    try:
                        norm.append({"post_id": int(it[0]), "tone": str(it[1])})
                    except (TypeError, ValueError):
                        pass
        else:
            continue
        cell["posts"] = norm
    return parsed


def compress_openrouter(text: str, llm_model) -> str:
    """Аналог compress() для OpenRouter. Возвращает JSON-строку в СХЕМЕ ПРОЕКТА
    (cells:[{cell_id,themes,summary,posts:[{post_id,tone}]}]) — совместимо с format_answer/
    validate/partition_cells — или бросает RuntimeError (ячейка уйдёт в failed -> ретрай пулом).

    Пул OpenRouter-Gemma забит (~33% проходит) -> агрессивный ретрай на 429.
    """
    logger.info(f"Request to OpenRouter model {llm_model}")
    payload = {
        "model": llm_model,
        "messages": [
            {"role": "system", "content": SYSTEM_INSTRUCTION},
            {"role": "user", "content": text},
        ],
        "temperature": 0,
        "max_tokens": 8000,
        # nemotron по умолчанию «думает вслух» -> reasoning-текст ломает JSON. Гасим.
        # Для не-reasoning моделей (gemma) OpenRouter поле просто игнорирует — безопасно.
        "reasoning": {"enabled": False},
    }
    headers = {"Authorization": f"Bearer {_OPENROUTER_KEY}", "Content-Type": "application/json"}
    # Полоса БОНУСНАЯ и пул забит (~33% проходит). Держать ячейку долгим ретраем нельзя —
    # она блокируется от прямой Gemma. Поэтому FAIL-FAST: пара коротких попыток и наверх;
    # раннер вернёт ячейку в пул (release_cell), её без штрафа заберёт прямая Gemma.
    ATTEMPTS, BACKOFF = 4, 8
    use_json_mode = True  # форсим JSON на успешных ответах; откатываем если провайдер 400-тит
    for attempt in range(ATTEMPTS):
        body = dict(payload)
        if use_json_mode:
            body["response_format"] = {"type": "json_object"}
        try:
            with httpx.Client(timeout=240) as c:
                resp = c.post(_OPENROUTER_URL, headers=headers, json=body)
        except httpx.HTTPError as error:
            logger.warning(f"{llm_model} http error, waiting {BACKOFF} sec {error}")
            time.sleep(BACKOFF)
            continue

        # провайдер не принял response_format -> откатываемся и повторяем без него (не тратит слот)
        if resp.status_code == 400 and use_json_mode:
            logger.warning(f"{llm_model} 400 на response_format, откат в plain-JSON режим")
            use_json_mode = False
            continue

        if resp.status_code == 429:
            logger.warning(f"{llm_model} 429 upstream (забитый пул), waiting {BACKOFF} sec")
            time.sleep(BACKOFF)
            continue
        if resp.status_code in (500, 502, 503, 504):
            logger.warning(f"{llm_model} {resp.status_code}, waiting {BACKOFF} sec")
            time.sleep(BACKOFF)
            continue
        if resp.status_code != 200:
            logger.warning(f"{llm_model} HTTP {resp.status_code}: {resp.text[:200]}")
            raise RuntimeError(f"{llm_model} HTTP {resp.status_code}")

        data = resp.json()
        choice = (data.get("choices") or [{}])[0]
        content = (choice.get("message") or {}).get("content", "") or ""
        finish = choice.get("finish_reason")
        usage = data.get("usage") or {}

        parsed = _extract_json(content)
        if not parsed or "cells" not in parsed:
            logger.warning(f"{llm_model} bad/truncated JSON (finish={finish}), retry")
            time.sleep(BACKOFF)
            continue

        _normalize_cells(parsed)
        logger.info(f"[USAGE] {llm_model} in={usage.get('prompt_tokens')} out={usage.get('completion_tokens')} finish={finish}")
        return json.dumps(parsed, ensure_ascii=False)

    raise RuntimeError(f"{llm_model} {ATTEMPTS} attempts to contact OpenRouter unsuccessful")