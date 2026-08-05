"""Раннер ЛИСТОВОГО прохода: одна часть author_part = один запрос к модели.

    python -m LLM_posts.main_parts          # (после того, как router() написан)

ЧТО ЭТО ЗА ФАЙЛ
    Новый раннер, а не правка main.py. main.py остаётся эталоном старого прохода
    по ячейкам и не трогается — по нему сверяют поведение, когда что-то разъедется.
    Лежит он теперь в _archive/ вместе с остальным нерабочим: эталон нужен для
    сверки, но в одной папке с боевым кодом путает, какой раннер настоящий.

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


def request_llm(payload, llm_model, tokens_input: int = 0):
    """Запрос к модели.

    tokens_input — плановый вес запроса из author_part.tokens_input. Идёт
    насквозь в compress, минутной калитке Геммы: та обязана знать вес ДО
    отправки, чтобы решить, влезает запрос в окно или ждать.
    """
    response = LLM_requests.compress(
        LLM_requests.serialize(payload),
        llm_model=llm_model,
        timeout_ms=LLM_requests.request_timeout_ms(llm_model),
        tokens_input=tokens_input,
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



async def router():
    logger.info("Router started work")
    await asyncio.gather(
        sweep_orphans(),
        launch_gemini(),
        # because gemma answering slowly (3-4 minutes), we're sending a stream of requests
        *[launch_gemma(i) for i in range(constants.GEMMA_WORKERS)],
    )


async def launch_gemini():
    logger.info("Gemini started work")
    while True:
        cells = await asyncio.to_thread(get_parts_gemini_giant)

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
            await asyncio.to_thread(release_unsent, cells, [])
            logger.error(f"Ddaily quote expired (code: {e.code}), "
                         f"sleeping for 15 min")
            await asyncio.sleep(60 * 15)
            break

        validate_response = validate_llm_response(response, GEMINI_MODEL)
        if not validate_response:
            await asyncio.to_thread(mark_failed_parts, posts)
            continue

        ok, bad, partial = LLM_requests.partition_cells(posts, validate_response)
        logger.info(f"posts ok={len(ok)} partial={len(partial)} bad={len(bad)}")
        await asyncio.to_thread(route_parts, ok, partial, bad)
        await asyncio.sleep(100)




# Минутная калитка Геммы переехала в LLM_requests: она обязана стоять вплотную
# к отправке, а не к вызывающему. Здесь она видела только 460 отправок из 1 458
# фактических — повторы крутятся внутри цикла compress и мимо этого файла не
# проходят. Разбор замера — в комментарии над _tpm_reserve.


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

        # Плановый вес запроса. Ждать место в минутном окне будет уже compress —
        # столько раз, сколько раз реально уйдёт запрос, включая повторы.
        # Считаем по cells, а не по posts: release_unsent мог что-то вернуть в
        # пул, но лишний десяток токенов в оценке безопаснее недостачи, а после
        # ответа окно всё равно поправится фактическим prompt_token_count.
        sent = sum(p.tokens_input for p in cells)

        try:
            response = await asyncio.to_thread(request_llm, posts, GEMMA_MODEL, sent)
        except SystemExit as e:
            await asyncio.to_thread(release_unsent, cells, [])
            logger.error(f"Ddaily quote expired (code: {e.code}), "
                         f"sleeping for 15 min")
            await asyncio.sleep(60 * 15)
            break

        validate_response = validate_llm_response(response, GEMMA_MODEL)
        if not validate_response:
            await asyncio.to_thread(mark_failed_parts, posts)
            continue

        ok, bad, partial = LLM_requests.partition_cells(posts, validate_response)
        logger.info(f"{tag} posts ok={len(ok)} partial={len(partial)} bad={len(bad)}")
        await asyncio.to_thread(route_parts, ok, partial, bad)

        # Паузы в конце итерации нет — темп держит калитка в LLM_requests,
        # перед каждой отправкой. Держать его в обоих местах значило бы считать
        # один и тот же бюджет дважды и тормозить полосу вдвое.





if __name__ == "__main__":   # иначе любой импорт модуля запустил бы боевой прогон
    asyncio.run(router())
