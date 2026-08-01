import time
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


Tone = Literal[ # список тегов, которые ЛЛМ применяет к каждому посту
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
}

# Потолок на один HTTP-запрос, МИЛЛИСЕКУНДЫ (HttpOptions.timeout меряет в мс).
# Без него google-genai ждёт буквально бесконечно: _api_client.py:845 —
# `float('inf') if self._http_options.timeout is None`. Оборванный коннект тогда
# держит застолблённую ячейку сколько угодно, и сметатель сирот отдаст её второму
# процессу, пока первый ещё висит.
# 15 минут: покрывают разгон Геммы (~13 мин на 16k токенов при 35 ток/с), для
# flash-lite с запасом (9 000 токенов выхода при 486 ток/с — около 18 секунд).
REQUEST_TIMEOUT_MS = 15 * 60 * 1000


def request_timeout_ms(llm_model: str) -> int:
    """Потолок на один запрос — ВРОЗЬ по моделям (решение фазы 4).

    Общие 15 минут — это потолок «чтобы не висело вечно», а не рабочий срок.
    Для flash-lite он в 7.5 раз больше её худшего честного ответа, то есть
    оборванный коннект держит часть застолблённой лишние 13 минут впустую.

        flash-lite  120 с   — 9 000 токенов выхода при 486 ток/с ≈ 18 с
        Гемма       600 с   — ~35 ток/с, полная часть законно идёт минуты

    Модуль-константа REQUEST_TIMEOUT_MS оставлена как есть: на ней стоит
    клиент, которым работает main.py (эталон старого прохода). Новый раннер
    передаёт таймаут запросом, через GenerateContentConfig.http_options.
    """
    if "gemma" in llm_model:
        return constants.REQUEST_TIMEOUT_MS_GEMMA
    return constants.REQUEST_TIMEOUT_MS_FLASH

# Код возврата процесса, когда исчерпана ДНЕВНАЯ квота модели.
# 3 занят main_gemma (пул ячеек пуст), поэтому 4.
RPD_EXHAUSTED = 4


# none <=> theme == 0 (правило в промпте; схемой не выразить)
Fit = Literal["core", "related", "none"]


class ThemeItem(BaseModel):
    id: int                                # 1..N, локально для ячейки; 0 не бывает
    # anchor ПЕРЕД name: имя строится из цитаты, а не наоборот. Замер A/B 01.08
    # (experiments/themes_ab.py, 6 ячеек, обе модели): родовых имён 4 из 20
    # против 0 из 22. У родового имени цитаты не существует — «японское
    # вооружение в игре» никто не писал, а «перебалансировка винтовки тип хей»
    # вычитывается из постов дословно.
    anchor: str
    name: str


class PostTone(BaseModel):
    post_id: int
    tone: Tone
    theme: int                             # 0 = ни к одной теме ячейки
    fit: Fit

class Cell(BaseModel):
    cell_id: int
    # порядок полей = порядок генерации: summary -> темы -> посты со ссылками на темы.
    # Раньше темы шли первыми и выходили родовыми: на этом шаге модель ещё
    # ничего конкретного не выложила, и дешёвый ответ — категория. Саммари при
    # том же промпте всегда было конкретным, то есть специфика у модели есть,
    # просто появлялась позже, чем нужна. Порядок здесь обязан совпадать с
    # порядком в prompt.txt — иначе модель читает две противоречащие инструкции.
    summary: str
    # нижней границы НЕТ: месяц из «+1» и «согласен» честно не имеет тем,
    # а вынужденная тема — это выдуманная тема (ложная привязка)
    themes: list[ThemeItem] = Field(max_length=8)
    posts: list[PostTone]

class BatchSummary(BaseModel):
    cells: list[Cell]          # список ячеек из слоя 2


load_dotenv()
_LLM_PROXY = os.getenv("LLM_PROXY") or None
_http_options = (
    types.HttpOptions(
        timeout=REQUEST_TIMEOUT_MS,
        client_args={"proxy": _LLM_PROXY},
        async_client_args={"proxy": _LLM_PROXY},
    )
) # нашли способ через mihomo, обновить

client = genai.Client(api_key=os.getenv("GOOGLE_API_KEY"), http_options=_http_options)





# промпт лежит рядом обычным текстом: правится без синтаксиса Python и без риска
# сломать импорт, а diff в git читается как текст, а не как код
SYSTEM_INSTRUCTION = (Path(__file__).resolve().parent / "prompt.txt").read_text(encoding="utf-8")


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


def compress(text: str, llm_model, timeout_ms: int | None = None) -> str:
    """
    Делаем запрос к LLM, получаем ответ

    timeout_ms — потолок на ЭТОТ запрос. None = как было: таймаут берётся с
    клиента (REQUEST_TIMEOUT_MS, 15 мин). Параметр добавлен ради раннера по
    частям, которому нужны разные потолки для flash-lite и Геммы
    (см. request_timeout_ms); main.py зовёт compress без него и работает
    ровно как работал.
    """
    logger.info(f"Request to LLM from model {llm_model}")

    for i in range(10):
        config_kwargs = dict(
            system_instruction=SYSTEM_INSTRUCTION,
            temperature=0,
            response_mime_type="application/json", # делаем так, чтобы модель отвечала в формате json
            response_schema=BatchSummary, # заставляем модель иметь конкретную форму json
        )
        if timeout_ms is not None:
            config_kwargs["http_options"] = types.HttpOptions(
                timeout=timeout_ms,
                client_args={"proxy": _LLM_PROXY},
                async_client_args={"proxy": _LLM_PROXY},
            )

        # Gemma не поддерживает thinking_config
        if "gemma" not in llm_model:
            config_kwargs["thinking_config"] = types.ThinkingConfig(thinking_budget=0)
        config = types.GenerateContentConfig(**config_kwargs)
        try:
            if "gemma" in llm_model:
                # Гемма медленная (~35 ток/с); не-стрим коннект висит без байтов
                # минуты и его рвёт промежуточный узел
                # Стрим гонит байты непрерывно, обрывов нет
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


            # если произошла проблема с квотой
            if error.code == 429:
                quota_id = None
                for d in error.details["error"]["details"]:
                    if d.get("@type", "").endswith("QuotaFailure"):
                        quota_id = d["violations"][0]["quotaId"]
                # если вышли за минутные лимиты
                if quota_id in TEMPORARY_ERRORS.values():
                    logger.warning(f"{llm_model} minute quota expired, waiting 60 sec")
                    time.sleep(60)
                    logger.info(f"{llm_model} resume work")
                    continue
                # если дневная квота испарилась
                if quota_id in FULL_ERRORS.values():
                    # Раньше тут стоял sleep(6 часов) + continue. Процесс при этом
                    # оставался живым, а взятая ячейка — застолблённой (model
                    # проставлен, status ещё NULL) все шесть часов. Сметатель сирот
                    # считает такую ячейку брошенной и отдаёт её второму процессу:
                    # два запроса на одну ячейку и перещёлкивание статуса.
                    # Плюс слепое ожидание переплачивает в среднем половину своей
                    # длины — момент снятия квоты нам неизвестен.
                    # Теперь процесс выходит. Взятая ячейка остаётся застолблённой
                    # (model проставлен, status NULL) — её должен вернуть в пул
                    # сметатель сирот, а паузу и перезапуск держит тот, кто запускал
                    # раннер. Ни того, ни другого пока НЕТ: до них прогон на дневной
                    # квоте останавливается насовсем и одна ячейка остаётся висеть.
                    logger.warning(f"{llm_model} daily quota expired, exit code {RPD_EXHAUSTED}")
                    sys.exit(RPD_EXHAUSTED)

                else:
                    logger.exception(f"{llm_model} 429 error but quota_id not in anything {quota_id}")
                    raise

            else:
                logger.exception(f"{llm_model} UNKOWN API error {error}")
                raise





        except Exception as error:
            logger.exception(f"{llm_model} UNKOWN error {error}")
            raise

        # успешно завершилось
        if finish == types.FinishReason.STOP:
            logger.info(f"[USAGE] {llm_model} in={usage.prompt_token_count} out={usage.candidates_token_count} total={usage.total_token_count}")
            return resp_text

        logger.error(f"3 Model {llm_model} error {finish}, {usage}")
        raise RuntimeError(f"{llm_model} bad finish_reason {finish}")
    raise RuntimeError(f"{llm_model} 10 attempts to contact with AI are unsuccessful")





def _check_cells(cells):
    """Проверка, что пост ссылается на верную ячейку в плане формата
    И испралвяет fit, если он выставлен некорректно"""

    for cell in cells:
        ids = {t["id"] for t in (cell.get("themes") or []) if isinstance(t, dict) and "id" in t}
        for post in cell.get("posts") or []:
            try:
                theme = int(post.get("theme") or 0) # если тема пришла не числом (без ИД)_
            except (TypeError, ValueError):
                theme = 0
            if theme not in ids: # не может найти тему просто - 0
                theme = 0
            fit = post.get("fit")
            if theme == 0:
                fit = "none"
            elif fit not in ("core", "related"): # если у поста стоит привязанность к теме, но при этом фит = none, то ставим related
                fit = "related"
            post["theme"], post["fit"] = theme, fit
    return cells


def format_answer(response):
    """Переводим ответ в корректный JSON, а не просто как текст"""

    try:
        parsed = json.loads(response)
    except json.JSONDecodeError:
        return None  # validate увидит None и забракует ячейку
    if not isinstance(parsed, dict) or "cells" not in parsed:
        return None  # ответ без cells: тот же случай, что битый JSON
    return _check_cells(parsed["cells"])

def partition_cells(cells, parsed):
    """Разбирает ответ модели по ячейкам: какие вернулись целыми, какие — в добор.

    cells - было отправлено LLM: [{'cell_id': int, 'posts': [{'post_id', 'text'}]}]
    parsed — отдала LLM (из format_answer):
             [{'cell_id': int, 'themes': [{'id','name'}], 'summary',
               'posts': [{'post_id', 'tone', 'theme', 'fit'}]}]

    Возвращает (ok, bad, partial):
      ok  — различие ячейкой отправленной и вернувшейся меньше
            constants.LOST_POSTS_PERCENT, пропавшие посты мы выкидываем из ячейки.
      bad — если ячейка не вернулась.
      partial - сама ячейка -, но теги постов закидываем в БД anyway
    """
    by_id = {}
    dupes = []
    for pc in parsed:
        cid = pc.get("cell_id")
        # если модель вернула один cell_id дважды — оставляем первый
        if cid in by_id:
            dupes.append(cid)
            continue
        by_id[cid] = pc

    # Лишний cell_id — это ГАЛЛЮЦИНАЦИЯ, а не мусор, и молчать о ней нельзя.
    # Раньше здесь стоял голый setdefault: ответ с чужим или повторным cell_id
    # просто не находил себе ячейку и исчезал без следа. При K=1 в ответе обязана
    # быть ровно одна ячейка — ровно та, что отправлена; всё остальное означает,
    # что модель спутала границы маркеров `===== CELL n =====`, и это надо видеть
    # в логе в момент, когда случилось, а не выяснять по расхождению счётчиков.
    sent_cell_ids = {c["cell_id"] for c in cells}
    foreign = set(by_id) - sent_cell_ids
    if foreign:
        logger.warning(f"LLM вернула {len(foreign)} чужих cell_id, не отправлявшихся "
                       f"в этом запросе: {sorted(foreign)} (отправлено "
                       f"{sorted(sent_cell_ids)})")
    if dupes:
        logger.warning(f"LLM вернула повторные cell_id {sorted(set(dupes))}, "
                       f"взят первый ответ на каждый")

    ok, bad, partial = [], [], []
    for cell in cells: # проходим по каждой ячейке
        sent_ids = {p["post_id"] for p in cell["posts"]}

        got = by_id.get(cell["cell_id"])
        if got is None:
            bad.append(cell)                       # ячейка не вернулась вообще
            continue

        got_posts = got.get("posts", [])
        got_ids = {p["post_id"] for p in got_posts}

        if got_ids == sent_ids and len(got_posts) == len(sent_ids):
            ok.append(got)                         # пришла целой — принимаем ответную
        else:

            got_valid_ids = sent_ids & got_ids # берем только те посты, которые есть в обоих списках (пришедшем и отдавшем)
            forgotten = sent_ids - got_valid_ids
            percents = len(forgotten)/ len(sent_ids) * 100

            seen = set()
            valid_posts = []
            for p in got_posts:
                pid = p["post_id"]

                if pid in got_valid_ids and pid not in seen:
                    seen.add(pid)
                    valid_posts.append(p)

            # Порог из constants, а не числом в коде: добор уменьшенным окном
            # иначе померил бы другой порог, и связать расхождение с этой строкой
            # было бы нечем. Значение не меняется — 6 (_run_2026-07-31.md §3.6).
            if percents >= constants.LOST_POSTS_PERCENT:
                logger.warning(f"Got {percents} lose "
                               f"(порог {constants.LOST_POSTS_PERCENT}%)")
                got["posts"] = valid_posts
                partial.append(got)

            else: # меньше 6% берем только валидные посты

                got["posts"] = valid_posts
                ok.append(got)


    return ok, bad, partial
