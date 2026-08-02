"""Раннер ЛИСТОВОГО прохода: одна часть author_part = один запрос к модели.

    python -m LLM_posts.main_parts          # (после того, как router() написан)

ЧТО ЭТО ЗА ФАЙЛ
    Новый раннер, а не правка main.py. main.py остаётся эталоном старого прохода
    по ячейкам и не трогается — по нему сверяют поведение, когда что-то разъедется.

ЧТО ЗДЕСЬ ГОТОВО, А ЧТО НЕТ
    Готова вся обвязка: отбор частей, сбор постов, запрос, разбор ответа и запись
    результата. НЕ написан router() — главный цикл. Это сделано намеренно: цикл
    держит темп, порядок полос и реакцию на пустой пул, и его пишет Кирилл.
    Ниже — контракт, которому цикл обязан удовлетворять, и инварианты, которые
    он не имеет права сломать.

ГРАНИЦА ВЛАДЕНИЯ КОЛОНОК
    Этот раннер пишет model/status/retries/summary/themes у author_part и
    tag/theme/fit у post_tag. Он НЕ ТРОГАЕТ author_month вообще — ни одной
    колонки. Одноимённые колонки author_month пишет reduce-проход. Двух
    владельцев у одной колонки нет; проверяется инвариантом 4.
"""
import constants
from LLM_posts import select_parts, collect_posts, LLM_requests
from database.db_functions import db_authorpart, db_post_tag
from database.uow import UnitOfWork
from helpers.logger import internal_logger as logger
import asyncio
import time
from collections import deque


# Полосы. Имена моделей — те же строки, что уходят в author_part.model.
GEMINI_MODEL = "models/gemini-3.1-flash-lite"
GEMMA_MODEL = "models/gemma-4-31b-it"


# --------------------------------------------------------------------------
# обвязка
# --------------------------------------------------------------------------

# ВСЯ ОБВЯЗКА НИЖЕ — СИНХРОННАЯ, И ЭТО НАМЕРЕННО.
# Внутри psycopg и HTTP-клиент google-genai, оба блокирующие. Пометить обёртку
# async толку нет — тело от этого асинхронным не станет, — а вреда много:
# asyncio.to_thread(f) вызывает f() в потоке и возвращает то, что f вернула. Для
# `async def` это КОРУТИНА, а не результат. cells стал бы объектом корутины,
# `if not cells` никогда бы не сработал, и дальше поехал бы мусор.
# Правило простое: тело блокирующее -> функция обычная -> вызов через to_thread.

def get_parts_gemini_giant():
    """Самая тяжёлая свободная часть"""
    return select_parts.gemini_giant_part(
        [constants.GEMINI_TOKENS_INPUT, constants.GEMINI_TOKENS_OUTPUT, GEMINI_MODEL])


def get_parts_gemini():
    """разбирает остаток корпуса."""
    return select_parts.gemini_part(
        [constants.GEMINI_TOKENS_INPUT, constants.GEMINI_TOKENS_OUTPUT, GEMINI_MODEL])


def get_parts_gemma():
    """ячейки для геммы."""
    return select_parts.gemma_part(
        [constants.GEMMA_TOKENS_INPUT, constants.GEMMA_TOKENS_OUTPUT, GEMMA_MODEL])


def get_posts(parts):
    """Из ячеек забираем посты и отдаем их."""
    return collect_posts.batch_posts_by_parts(parts)


def release_unsent(parts, payload):
    """Части, которые get_posts выбросил, вернуть в пул.

    batch_posts_by_parts не кладёт в запрос часть без постов (collect_posts:82-86)
    и в докстринге требует, чтобы вызывающий вернул разницу. Проверки `if not
    payload` для этого мало: она ловит только случай, когда пусты ВСЕ части, а у
    Геммы при K=2 выпадает одна из двух — payload непустой, итерация едет дальше,
    и выброшенная часть остаётся с model IS NOT NULL до сметателя.
    """
    sent = {cell["cell_id"] for cell in payload}
    lost = [p.id for p in parts if p.id not in sent]
    if not lost:
        return 0
    with UnitOfWork() as uow:
        for part_id in lost:
            db_authorpart.release_part(uow.session, part_id)
    logger.warning(f"вернул в пул {len(lost)} частей без постов: {lost}")
    return len(lost)


def request_llm(payload, llm_model):
    """Запрос к модели"""
    response = LLM_requests.compress(
        LLM_requests.serialize(payload),
        llm_model=llm_model,
        timeout_ms=LLM_requests.request_timeout_ms(llm_model),
    )
    logger.info(f"Got response from {llm_model}")
    return response


def validate_llm_response(response, llm_model):
    """JSON, форма, ремонт theme/fit. None = ответ негоден целиком."""
    validated = LLM_requests.format_answer(response)
    if not validated:
        logger.warning(f"{llm_model} couldn't validate json")
        return False
    return validated


def mark_failed_parts(payload):
    """Весь запрос негоден: все его части — в failed, retries +1."""
    with UnitOfWork() as uow:
        for cell in payload:
            db_authorpart.part_failed_status(uow.session, cell["cell_id"])
    logger.info(f"marked {len(payload)} parts failed")


def route_parts(ok, partial, bad):
    """Разложить результат по БД. Полный аналог main.route_cells, но на частях.

    ok      — часть вернулась целой или потеряла меньше LOST_POSTS_PERCENT:
              статус True, summary и themes части, теги всех вернувшихся постов;
    partial — потеряно больше порога: теги пишем (они честные), саму часть
              помечаем failed, чтобы её перевывели;
    bad     — часть не вернулась вовсе: только failed, посты не трогаем.

    Теги пишутся ТОЛЬКО через update_post_tag_in_part: post_tag.theme — это
    локальный id темы внутри части, и пост из чужой части получил бы номер из
    чужого словаря. rowcount = 0 означает именно такой случай и логируется.
    """
    with UnitOfWork() as uow:
        for got in ok:
            db_authorpart.part_success_status(
                uow.session, got["cell_id"], got.get("summary"), got.get("themes"))
            _write_tags(uow.session, got)
        for got in partial:
            _write_tags(uow.session, got)
            db_authorpart.part_failed_status(uow.session, got["cell_id"])
        for cell in bad:
            db_authorpart.part_failed_status(uow.session, cell["cell_id"])


def _write_tags(session, got):
    """Добавляем в БД тему и тип привязки к тебе для поста (Если отсутствует, тема - 0)"""
    part_id = got["cell_id"]
    stray = 0
    for post in got["posts"]:
        rows = db_post_tag.update_post_tag_in_part(
            session, part_id, post["post_id"], post["tone"],
            post.get("theme"), post.get("fit"))
        if rows == 0:
            stray += 1
    if stray:
        logger.warning(f"part {part_id}: {stray} постов не принадлежат этой части, "
                       f"разметка для них НЕ записана")


async def sweep_orphans():
    """Может произойти баг, что ячейка при запросе к LLM не даст ответ
    В таком случае ячейка model останется заполненной, но статуса не будет
    Поэтому очищаем все ячейки, где есть модель, но нет статуса, если прошло больше SWEEPER_TIME_MIN с момента создания"""
    logger.info("Cleaner started work")
    while True:

        with UnitOfWork() as uow:
            rows = db_authorpart.get_bugged_parts(uow.session, constants.SWEEPER_TIMER_MIN)
            for (part_id,) in rows:
                db_authorpart.release_part(uow.session, part_id)

        await asyncio.sleep(60 * constants.SWEEPER_TIMER_MIN)


# а что если я вызову _write_tags внутри route_parts, а почему нет? А, она уже вызывается, облом xDDDDD

async def router():
    logger.info("Router started work")
    await asyncio.gather(
        sweep_orphans(),
        launch_gemini(),
        # Гемма идёт в несколько потоков, flash — в один, и это не симметрия ради
        # симметрии. У flash потолок суточный (RPD 500): сколько запросов ни
        # запускай разом, за сутки пройдёт 500, и второй воркер только сожжёт
        # квоту быстрее. У Геммы потолок минутный и меряет ТОЛЬКО вход, то есть
        # ограничивает, сколько запросов можно НАЧАТЬ в минуту, а не сколько их
        # может идти одновременно. Ответ она отдаёт ~192 с, за это время в
        # минутный лимит влезает ещё несколько стартов — они и простаивали.
        #
        # Замер 02.08: flash 425 частей/сутки на полосу в 2 246 = 5.3 суток,
        # Гемма 867 на полосу в 7 272 = 8.4 суток. Критический путь был у Геммы,
        # а не у flash, как считалось при планировании. Три воркера убирают её
        # с него (2.8 суток), четвёртый — запас.
        *[launch_gemma(i) for i in range(constants.GEMMA_WORKERS)],
    )


async def launch_gemini():
    logger.info("Gemini started work")
    while True:
        # to_thread обязателен: get_parts_*, get_posts, request_llm и route_parts
        # синхронные (psycopg + HTTP). Вызванные напрямую из корутины, они держат
        # весь event loop — Гемма и сметатель стояли бы, пока flash-lite ждёт ответ.
        cells = await asyncio.to_thread(get_parts_gemini_giant)  # посмотрел как берется, проверка на константу уже в самой функции _colect, мне не нравится, когда такая логика прямо внутри БД
        # хз, мне нравилось, как выглядело тут все gemini_first_cell, ну ладно, потом разберусь в коде
        # сейчас вызывать не буду вызов оставшихся частей для гемини
        # сделаю для гемини, потом для геммы скопирую

        if not cells:
            break

        posts = await asyncio.to_thread(get_posts, cells)
        await asyncio.to_thread(release_unsent, cells, posts)
        if not posts:
            logger.warning("got cells, but didn't found posts")
            continue

        started = time.monotonic()
        try:
            response = await asyncio.to_thread(request_llm, posts, GEMINI_MODEL)
        except SystemExit as e:
            # compress зовёт sys.exit(RPD_EXHAUSTED=4) прямо из-под запроса.
            # Через to_thread SystemExit прилетает сюда, а из gather уронил бы
            # ВЕСЬ процесс — вместе с Геммой, у которой работы ещё на трое суток,
            # и со сметателем. Гасим на границе полосы: встаёт только flash-lite.
            await asyncio.to_thread(release_unsent, cells, [])
            logger.error("daily quote expired")
            break

        validate_response = validate_llm_response(response, GEMINI_MODEL)
        if not validate_response:
            await asyncio.to_thread(mark_failed_parts, posts)
            continue

        ok, bad, partial = LLM_requests.partition_cells(posts, validate_response)
        logger.info(f"posts ok={len(ok)} partial={len(partial)} bad={len(bad)}")
        await asyncio.to_thread(route_parts, ok, partial, bad)

        # ТЕМП ПО RPD. Ограничение flash-lite — запросы в сутки, а не токены:
        # 86 400 / 500 = 173 с, с маржой 0.85 — 203 с. Фиксированные 60 с сожгли
        # бы суточную квоту за 8.3 часа, дальше sys.exit(4) и ручной подъём.
        # Ровный темп держит процесс живым все сутки.
        await asyncio.sleep(100)




# --------------------------------------------------------------------------
# ОБЩАЯ КАЛИТКА ПО TPM ГЕММЫ
# --------------------------------------------------------------------------
# Воркеров у Геммы несколько, а минутный лимит входа на всех ОДИН. Пауза в конце
# итерации этого не умеет по устройству: она считает бюджет по своему запросу и
# исходит из того, что весь TPM её. Четверо таких независимо решат, что им можно
# по 14 500, и в первую же минуту отправят вчетверо больше лимита — три из
# четырёх поймают 429, а 429 теперь бракует часть, а не просто ждёт.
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
# Поэтому калитка помнит, СКОЛЬКО УШЛО за последнюю минуту, и пропускает запрос
# только если он вместе с уже отправленным влезает в лимит. Не влезает — ждёт,
# пока самая старая отправка выпадет из окна.
#
# Здесь спать ПОД ЛОКОМ обязательно, в отличие от версии с интервалами: пока
# один ждёт освобождения окна, никто другой отправлять не должен — иначе он
# займёт то самое место, которого ждут. Очередь получается FIFO, и это правильно.
_gemma_gate = asyncio.Lock()
_gemma_window: deque[tuple[float, int]] = deque()   # (когда отправили, сколько токенов)

# tokens_input ЗАНИЖЕН, и калитка обязана это учитывать — иначе она считает свой
# лимит, а Гугл свой. Формула нарезки (char_sum/3.267 + 10.46*post_count + 1624)
# мерялась 23.07, когда prompt.txt весил меньше; реальный вес промпта 4 338
# токенов. Замер по логу 02.08 на 195 парах flash (K=1, план и факт сходятся
# один в один): медиана факт/план 1.114, разброс 0.98-1.32. У Геммы медиана
# 1.143, но пар меньше и часть из них смазана 504-ми.
# Берём 1.15 — по медиане с небольшим запасом. Оставлять это на PACE_MARGIN
# нельзя: 0.85 * 1.15 = 0.98, то есть запаса не остаётся вовсе.
GEMMA_INPUT_UNDERCOUNT = 1.15


async def gemma_tpm_slot(sent: int) -> float:
    """Пропустить запрос весом sent, не выходя за минутный лимит входа.

    Возвращает, сколько пришлось прождать.

    14 500 берётся из constants.GEMMA_TPM_INPUT и только оттуда: рядом ходит RPD
    Геммы = 14 400, числа отличаются на сотню и означают разное.
    """
    began = time.monotonic()
    cap = constants.GEMMA_TPM_INPUT * constants.PACE_MARGIN
    sent = int(sent * GEMMA_INPUT_UNDERCOUNT)

    async with _gemma_gate:
        while True:
            now = time.monotonic()
            while _gemma_window and now - _gemma_window[0][0] >= 60:
                _gemma_window.popleft()

            used = sum(tok for _, tok in _gemma_window)

            # `not _gemma_window` — предохранитель от вечного ожидания: часть
            # тяжелее самого лимита (замер 01.08: 180 частей полосы Геммы весят
            # больше TPM целиком) не влезет в пустое окно никогда. Такую
            # пропускаем одну и даём ей честно отбиться 429 — это работа
            # отдельного прохода по проваленным, а не повод повесить полосу.
            if used + sent <= cap or not _gemma_window:
                _gemma_window.append((now, sent))
                return time.monotonic() - began

            await asyncio.sleep(60 - (now - _gemma_window[0][0]))


async def launch_gemma(worker_no: int = 0):
    # Номер воркера идёт в каждую строку лога. Без него четыре одинаковые полосы
    # пишут вперемешку и по логу нельзя сказать, один запрос висит десять минут
    # или четыре разных отвечают по две с половиной.
    tag = f"gemma#{worker_no}"
    logger.info(f"{tag} started work")
    while True:
        cells = await asyncio.to_thread(get_parts_gemma)

        if not cells:
            logger.info(f"{tag}: свободных частей нет, полоса закрыта")
            break

        posts = await asyncio.to_thread(get_posts, cells)
        await asyncio.to_thread(release_unsent, cells, posts)
        if not posts:
            logger.warning(f"{tag} got cells, but didn't found posts")
            continue

        # Ждём СВОЙ отрезок минутного лимита и только потом отправляем. Раньше
        # тут стоял отсчёт времени под паузу в конце итерации — теперь темп
        # держится до запроса, а не после: TPM меряет токены между ОТПРАВКАМИ.
        sent = sum(p.tokens_input for p in cells)
        waited = await gemma_tpm_slot(sent)
        if waited > 1:
            logger.info(f"{tag}: ждал очереди по TPM {waited:.0f} с, вход {sent} токенов")

        try:
            response = await asyncio.to_thread(request_llm, posts, GEMMA_MODEL)
        except SystemExit as e:
            await asyncio.to_thread(release_unsent, cells, [])
            logger.error(f"{tag}: daily quote expired, stopping")
            break

        validate_response = validate_llm_response(response, GEMMA_MODEL)
        if not validate_response:
            await asyncio.to_thread(mark_failed_parts, posts)
            continue

        ok, bad, partial = LLM_requests.partition_cells(posts, validate_response)
        logger.info(f"{tag} posts ok={len(ok)} partial={len(partial)} bad={len(bad)}")
        await asyncio.to_thread(route_parts, ok, partial, bad)

        # Паузы в конце итерации больше нет — темп держит gemma_tpm_slot перед
        # отправкой. Держать его в обоих местах значило бы считать один и тот же
        # бюджет дважды и тормозить полосу вдвое.





if __name__ == "__main__":   # иначе любой импорт модуля запустил бы боевой прогон
    asyncio.run(router())
