import time
import threading
from collections import deque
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
    'req_per_day_project': 'GenerateRequestsPerDayPerProjectPerModel-FreeTier',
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


# --------------------------------------------------------------------------
# КАЛИТКА ПО МИНУТНОМУ ЛИМИТУ ВХОДА (TPM)
# --------------------------------------------------------------------------
# Воркеров у Геммы несколько, а минутный лимит входа на всех ОДИН. Калитка
# помнит, сколько токенов ушло за последнюю минуту, и пропускает запрос только
# если он вместе с уже отправленным влезает в лимит. Не влезает — ждёт, пока
# самая старая отправка выпадет из окна.
#
# СРЕДНИЙ ТЕМП НЕ РАВЕН ОКНУ, И ЭТО ЗАМЕРЕНО. Первая версия калитки разводила
# запросы по интервалу, пропорциональному весу: после 9 778 токенов следующий
# слот через 9778/12325*60 = 47.6 с. Среднее выходило ровно под лимит, а бой
# показал 429 через полторы минуты после старта:
#     13:54:32  9 778 токенов
#     13:55:20  7 649 токенов   (48 с спустя — интервал выдержан)
#     13:55:21  minute quota expired
# В окне 13:54:32-13:55:32 набежало 17 427 при лимите 14 500. Гугл меряет сумму
# за 60 секунд, а не среднюю скорость, и два соседних запроса законно попадают
# в одно окно.
#
# ПОЧЕМУ КАЛИТКА ЖИВЁТ ЗДЕСЬ, А НЕ У ВЫЗЫВАЮЩЕГО. Вторая версия — уже с окном —
# стояла в main_parts.launch_gemma, по одному проходу на итерацию цикла. Замер
# по логу 03.08 за 17 часов:
#     успешных ответов Геммы          577
#     повторов внутри compress        881   (258 из них DEADLINE_EXCEEDED)
#     итераций launch_gemma           460   <- столько отправок видела калитка
#     раз калитка кого-то придержала    0
#     429 «минутная квота»            396
# Калитка считала 460 отправок = 4 500 токенов в минуту при пороге 12 325 и
# честно не тормозила никого ни разу. Гугл при этом видел 577 + 881 = 1 458
# отправок = 14 300 токенов в минуту при лимите 14 500 — то есть упор в потолок.
# Расхождение ровно в повторах: они крутятся внутри цикла compress и мимо
# вызывающего не проходят. Причём это самоподдерживается — 429 по минутной
# квоте отправляет ТЕ ЖЕ токены заново и снова забивает окно; 34 части так
# добрались до порога minute_429 и ушли в failed ни за что.
#
# Правило простое: калитка обязана стоять вплотную к отправке. Отсюда и поток
# вместо корутины — compress зовут через asyncio.to_thread, и синхронизировать
# потоки надо потоковым локом.
#
# Спать ПОД ЛОКОМ обязательно: пока один ждёт освобождения окна, никто другой
# отправлять не должен — иначе он займёт то самое место, которого ждут.
_tpm_lock = threading.Lock()
_tpm_window: deque[list] = deque()      # [когда отправили, сколько токенов]

# tokens_input ЗАНИЖЕН, и калитка обязана это учитывать — иначе она считает свой
# лимит, а Гугл свой. Формула нарезки (char_sum/3.267 + 10.46*post_count + 1624)
# мерялась 23.07, когда prompt.txt весил меньше. Замер по логу 02.08 на 195
# парах flash: медиана факт/план 1.114, разброс 0.98-1.32; у Геммы медиана 1.143.
# Берём 1.15 — по медиане с небольшим запасом. Оставлять это на PACE_MARGIN
# нельзя: 0.85 * 1.15 = 0.98, то есть запаса не остаётся вовсе.
# Поправка нужна только на ПЕРВУЮ отправку: как только пришёл usage, оценка в
# окне заменяется фактическим prompt_token_count (_tpm_correct).
TPM_UNDERCOUNT = 1.15

# Реальный вес prompt.txt, замер 02.08. Нужен запасному счёту веса запроса,
# когда вызывающий не передал tokens_input (main.py).
PROMPT_TOKENS = 4_338


def _tpm_reserve(sent: int) -> tuple[list, float]:
    """Занять место в минутном окне под запрос весом sent токенов.

    Возвращает (запись в окне, сколько прождали). Запись отдаётся наружу живой:
    когда придёт usage, оценку в ней меняют на факт.

    14 500 берётся из constants.GEMMA_TPM_INPUT и только оттуда: рядом ходит RPD
    Геммы = 14 400, числа отличаются на сотню и означают разное.
    """
    began = time.monotonic()
    cap = constants.GEMMA_TPM_INPUT * constants.PACE_MARGIN
    sent = int(sent * TPM_UNDERCOUNT)

    with _tpm_lock:
        while True:
            now = time.monotonic()
            while _tpm_window and now - _tpm_window[0][0] >= 60:
                _tpm_window.popleft()

            used = sum(tok for _, tok in _tpm_window)

            # `not _tpm_window` — предохранитель от вечного ожидания: часть
            # тяжелее самого лимита (замер 01.08: 180 частей полосы Геммы весят
            # больше TPM целиком) не влезет в пустое окно никогда. Такую
            # пропускаем одну и даём ей честно отбиться 429 — это работа
            # отдельного прохода по проваленным, а не повод повесить полосу.
            if used + sent <= cap or not _tpm_window:
                entry = [now, sent]
                _tpm_window.append(entry)
                return entry, time.monotonic() - began

            time.sleep(60 - (now - _tpm_window[0][0]))


def _tpm_correct(entry: list, actual: int) -> None:
    """Заменить оценку веса в окне фактическим prompt_token_count.

    Запись могла уже выпасть из окна — тогда правка просто ни на что не влияет.
    Под локом, потому что рядом это же окно суммируют.
    """
    with _tpm_lock:
        entry[1] = actual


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


def compress(text: str, llm_model, timeout_ms: int | None = None,
             tokens_input: int = 0) -> str|None:
    """
    Делаем запрос к LLM, получаем ответ

    timeout_ms — потолок на ЭТОТ запрос. None = как было: таймаут берётся с
    клиента (REQUEST_TIMEOUT_MS, 15 мин). Параметр добавлен ради раннера по
    частям, которому нужны разные потолки для flash-lite и Геммы
    (см. request_timeout_ms); main.py зовёт compress без него и работает
    ровно как работал.

    tokens_input — плановый вес запроса, для минутной калитки Геммы. 0 = не
    сказали: тогда вес прикидываем по длине текста, чтобы калитка не считала
    отправку бесплатной.
    """
    logger.info(f"Request to LLM from model {llm_model}")

    minute_429 = 0
    # Калитка только у Геммы: её TPM (14 500) на порядок ниже, чем у flash-lite,
    # а flash упирается не в минуту, а в сутки — её темп держит пауза в раннере.
    paced = "gemma" in llm_model
    if paced and tokens_input <= 0:
        tokens_input = int(len(text) / 3.267) + PROMPT_TOKENS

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

        # Ждём своё место в минутном окне и только потом отправляем. Это ВНУТРИ
        # цикла намеренно: каждая попытка — отдельная отправка, и Гугл считает
        # её вход заново. Повтор после 429 или после DEADLINE_EXCEEDED стоит
        # ровно столько же токенов, сколько первая попытка.
        slot = None
        if paced:
            slot, waited = _tpm_reserve(tokens_input)
            if waited > 1:
                logger.info(f"{llm_model} ждал минутного окна {waited:.0f} с, "
                            f"попытка {i + 1}, вход ~{tokens_input} токенов")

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

                # Факт вместо оценки: теперь окно считает по тем же числам, что
                # и Гугл. Оценка нужна была только чтобы занять место до ответа.
                if slot is not None and usage is not None:
                    _tpm_correct(slot, usage.prompt_token_count)
            else:


                response = client.models.generate_content(
                    model=llm_model,
                    contents=text,
                    config=config,
                )
                resp_text = response.text
                usage = response.usage_metadata
                if not response.candidates:
                    reason = getattr(response.prompt_feedback, "block_reason", None)
                    logger.error(f"{llm_model} content denied ({reason})")
                    return ""
                    # иногда ЛЛМ может забраковать оценивать то, что ей дали
                    # и выдает такой ответ, который будет постоянным для данной ячейки
                    return None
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
                    # больше 3 раз - закрываем замер без ничего
                    minute_429 += 1
                    if minute_429 >= 8: # should not be longer than cycle itself
                        logger.error(
                            f"{llm_model}: минутная квота отбила запрос {minute_429} раза "
                            f"подряд — он не влезает в TPM. Отдаю часть в failed.")
                        return ""
                    logger.warning(f"{llm_model} minute quota expired, waiting 60 sec")
                    time.sleep(60)
                    logger.info(f"{llm_model} resume work")
                    continue
                if quota_id in FULL_ERRORS.values():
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

        # если ничего не дала - значит произошла одна из ошибок модели. гугл постоянно их обновляет, легче ловить так


        logger.error(f"3 Model {llm_model} error {finish}, {usage}")
        return ""
    raise RuntimeError(f"{llm_model} attempts to contact with AI are unsuccessful")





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
