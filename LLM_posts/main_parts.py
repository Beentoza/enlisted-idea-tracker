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


# Полосы. Имена моделей — те же строки, что уходят в author_part.model.
GEMINI_MODEL = "models/gemini-3.1-flash-lite"
GEMMA_MODEL = "models/gemma-3-27b-it"


# --------------------------------------------------------------------------
# обвязка
# --------------------------------------------------------------------------

def get_parts_gemini_giant():
    """Сид flash-lite: самая тяжёлая свободная часть в бюджете модели."""
    return select_parts.gemini_giant_part(
        [constants.GEMINI_TOKENS_INPUT, constants.GEMINI_TOKENS_OUTPUT, GEMINI_MODEL])


def get_parts_gemini():
    """flash-lite без верхнего ограничения — разбирает остаток корпуса."""
    return select_parts.gemini_part(
        [constants.GEMINI_TOKENS_INPUT, constants.GEMINI_TOKENS_OUTPUT, GEMINI_MODEL])


def get_parts_gemma():
    """Гемма: только части, чья ячейка целиком влезает в её бюджет."""
    return select_parts.gemma_part(
        [constants.GEMMA_TOKENS_INPUT, constants.GEMMA_TOKENS_OUTPUT, GEMMA_MODEL])


def get_posts(parts):
    """Части -> payload. cell_id в payload — это author_part.id."""
    return collect_posts.batch_posts_by_parts(parts)


def request_llm(payload, llm_model):
    """Запрос к модели со СВОИМ для этой модели таймаутом (решение фазы 4)."""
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
    bad     — часть не вернулась вовсе: только failed, постов не трогаем.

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


def sweep_orphans():
    """Вернуть в пул части, застолблённые дольше SWEEPER_TIMER_MIN минут.

    Сирота = model проставлен, status всё ещё NULL, created_at старше отсечки.
    Это процесс, умерший между застолблением и записью результата.
    Зовётся из отдельного сметателя раз в SWEEPER_POLL_SEC, НЕ из router().
    """
    with UnitOfWork() as uow:
        rows = db_authorpart.get_bugged_parts(uow.session, constants.SWEEPER_TIMER_MIN)
        for (part_id,) in rows:
            db_authorpart.release_part(uow.session, part_id)
        if rows:
            logger.warning(f"свипер вернул в пул {len(rows)} зависших частей")
        return len(rows)


# --------------------------------------------------------------------------
# главный цикл — ПИШЕТ КИРИЛЛ
# --------------------------------------------------------------------------

def router():
    """КОНТРАКТ ГЛАВНОГО ЦИКЛА. Реализации здесь нет намеренно.

    ФОРМА ЦИКЛА (одна итерация = один запрос к модели)

        1. parts = get_parts_*()        отбор И застолбление одним шагом
           если пусто            -> полоса исчерпана, перейти к следующей;
                                    если исчерпаны все — выйти, НЕ крутиться
        2. payload = get_posts(parts)
           если пусто            -> части без постов уже отсеяны и залогированы,
                                    их надо ВЕРНУТЬ В ПУЛ (release_part), иначе
                                    они останутся застолблёнными навсегда
        3. response = request_llm(payload, model)
        4. validated = validate_llm_response(response, model)
           если False            -> mark_failed_parts(payload), продолжить
        5. ok, bad, partial = LLM_requests.partition_cells(payload, validated)
        6. route_parts(ok, partial, bad)

    ЧТО ЦИКЛ ОБЯЗАН ДЕРЖАТЬ

    - ПУСТОЙ ПУЛ ЗАВЕРШАЕТ РАННЕР. select_cells.gemini_first_cell возвращает
      [] и на «пусто», и на «ничего не влезло»; main.router на этом выходит по
      `if not cells: break`. Здесь так же: пустой список — выход, не continue.
      Иначе вечный цикл на пустом пуле (баг 3 фазы 1).

    - ЧАСТЬ, ВЗЯТАЯ В РАБОТУ, ВСЕГДА ПОЛУЧАЕТ ИСХОД. После update_part она
      застолблена. Любой путь выхода из итерации обязан кончиться либо
      part_success_status, либо part_failed_status, либо release_part. Не
      кончился — часть висит до сметателя. Особенно это касается веток
      «постов нет» и «исключение по дороге».

    - ТЕМП. Пауз в цикле нет и сейчас: main.py держит темп тем, что упирается
      в RPM и ест 429 с паузой 60 с (`import time` на строке 6 main.py не
      используется вовсе). Для K=1 запросов станет больше, а не меньше:
      9 518 частей против 8 622 ячеек. Решить это явно, а не оставить на 429.

    - ДНЕВНАЯ КВОТА. LLM_requests.compress при исчерпании RPD зовёт
      sys.exit(RPD_EXHAUSTED=4) прямо из-под запроса. Взятая часть остаётся
      застолблённой — её подберёт сметатель. Цикл не должен пытаться это
      перехватывать; паузу и перезапуск держит тот, кто запускает раннер.

    - ПОРЯДОК ПОЛОС. Гемма разбирает свою полосу (ячейка целиком влезает),
      flash-lite — остальное. get_parts_gemini() без верхней границы обязан
      идти ПОСЛЕДНИМ: он забирает всё подряд, и если позвать его раньше, он
      съест и то, что предназначалось Гемме.

      При этом get_parts_gemini() — СТРАХОВКА, а не рабочая ветка: при
      согласованных константах она недостижима (доказательство и замер на
      полном корпусе — в докстринге select_parts.gemini_part). Если она вернула
      хоть одну часть, в лог уйдёт ERROR: константы разошлись с нарезкой.
      Цикл на это реагировать не должен — это сигнал человеку.

    ИНВАРИАНТЫ (проверять после прогона, SQL — в отчёте к задаче)

    1. Одна часть = один запрос при K=1.
       Число запросов в логе == число частей, взятых в работу.

    2. Части одной ячейки не уходят в разные модели.
       select count(*) from (
         select author_month_id from author_part where model is not null
         group by 1 having count(distinct model) > 1) q;   -> 0

    3. post_tag.part_id проставлен у каждого поста, у которого есть tag.
       select count(*) from post_tag where tag is not null and part_id is null; -> 0

    4. Ни одна строка author_month не изменена листовым проходом.
       Снять до старта и сверить после:
       select count(*), count(*) filter (where model is not null),
              count(*) filter (where status is not null),
              count(*) filter (where summary is not null),
              count(*) filter (where themes is not null),
              coalesce(sum(retries),0)
       from author_month;

    ПАРАМЕТРЫ, КОТОРЫЕ ЦИКЛ БЕРЁТ ИЗ constants (решения фазы 4)
        REQUEST_TIMEOUT_MS_FLASH / _GEMMA   120 с / 600 с  (уже вшито в request_llm)
        MAX_PART_RETRIES                    4
        PART_DEADLINE_MIN_FLASH / _GEMMA    10 / 30 мин
        SWEEPER_TIMER_MIN                   60
        SWEEPER_POLL_SEC                    300
    """
    raise NotImplementedError(
        "Главный цикл пишет Кирилл — контракт и инварианты в докстринге router()")


if __name__ == "__main__":   # иначе любой импорт модуля запустил бы боевой прогон
    router()
