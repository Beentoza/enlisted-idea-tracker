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
        launch_gemma(),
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
            logger.warning(f"{GEMINI_MODEL} got cells, but didn't found posts")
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
            logger.error(f"{GEMINI_MODEL}: суточная квота исчерпана (код {e.code}), "
                         f"полоса остановлена; Гемма и сметатель продолжают")
            break

        validate_response = validate_llm_response(response, GEMINI_MODEL)
        if not validate_response:
            await asyncio.to_thread(mark_failed_parts, posts)
            continue

        ok, bad, partial = LLM_requests.partition_cells(posts, validate_response)
        logger.info(f"{GEMINI_MODEL} posts ok={len(ok)} partial={len(partial)} bad={len(bad)}")
        await asyncio.to_thread(route_parts, ok, partial, bad)

        # ТЕМП ПО RPD. Ограничение flash-lite — запросы в сутки, а не токены:
        # 86 400 / 500 = 173 с, с маржой 0.85 — 203 с. Фиксированные 60 с сожгли
        # бы суточную квоту за 8.3 часа, дальше sys.exit(4) и ручной подъём.
        # Ровный темп держит процесс живым все сутки.
        budget = 86_400 / (constants.RPD_FLASH * constants.PACE_MARGIN)
        await asyncio.sleep(max(0.0, budget - (time.monotonic() - started)))




async def launch_gemma():
    logger.info("Gemma started work")
    while True:
        cells = await asyncio.to_thread(get_parts_gemma)

        if not cells:
            break

        posts = await asyncio.to_thread(get_posts, cells)
        await asyncio.to_thread(release_unsent, cells, posts)
        if not posts:
            logger.warning(f"{GEMMA_MODEL} got cells, but didn't found posts")
            continue

        # Отсчёт темпа — от момента запроса: TPM меряет токены между отправками,
        # а не между концами итераций.
        started = time.monotonic()
        try:
            response = await asyncio.to_thread(request_llm, posts, GEMMA_MODEL)
        except SystemExit as e:
            await asyncio.to_thread(release_unsent, cells, [])
            logger.error(f"{GEMMA_MODEL}: квота исчерпана (код {e.code}), "
                         f"полоса остановлена; flash-lite и сметатель продолжают")
            break

        validate_response = validate_llm_response(response, GEMMA_MODEL)
        if not validate_response:
            await asyncio.to_thread(mark_failed_parts, posts)
            continue

        ok, bad, partial = LLM_requests.partition_cells(posts, validate_response)
        logger.info(f"{GEMMA_MODEL} posts ok={len(ok)} partial={len(partial)} bad={len(bad)}")
        await asyncio.to_thread(route_parts, ok, partial, bad)

        # ПАУЗА ПО TPM, а не по числу запросов. Размерность: токены / (токены в
        # минуту) = минуты, ×60 = секунды. Отправил ровно TPM — ждёшь минуту.
        #
        # 14 500 — это GEMMA_TPM_INPUT. Рядом ходит RPD Геммы = 14 400: числа
        # отличаются на сотню, означают разное, и подставленное вручную легко
        # оказывается не тем. Поэтому только из constants, без литералов.
        #
        # Вычитаем время самого запроса: Гемма идёт ~35 ток/с и на части при K=2
        # генерирует ~85 с при бюджете паузы ~45 с. То есть она ограничивает себя
        # скоростью генерации и до TPM не дотягивается — max(0, ...) даст ноль и
        # спать не будет. Если модель начнёт отвечать быстрее, пауза включится
        # сама, без правки кода.
        sent = sum(p.tokens_input for p in cells)
        budget = sent / (constants.GEMMA_TPM_INPUT * constants.PACE_MARGIN) * 60
        await asyncio.sleep(max(0.0, budget - (time.monotonic() - started)))





if __name__ == "__main__":   # иначе любой импорт модуля запустил бы боевой прогон
    asyncio.run(router())
