"""Смоук боевого раннера по частям: N реальных запросов, дальше стоп.

    python -m experiments._smoke_parts --band flash --n 2
    python -m experiments._smoke_parts --band gemma --n 2
    python -m experiments._smoke_parts --band gemma --n 1 --heavy
    python -m experiments._smoke_parts --band both  --n 1 --no-pace
    python -m experiments._smoke_parts --release 1204 1205        # вернуть в пул

ПОЧЕМУ НЕ ПРОСТО main_parts С ctrl-C
    Ctrl-C приходит в произвольной точке и может прилететь между запросом и
    записью результата — часть останется застолблённой, и смоук будет неотличим
    от настоящего зависания. Здесь ограничение стоит в ЕДИНСТВЕННОМ месте, где
    итерация начинается: селектор после N вызовов отдаёт пустой список, штатная
    ветка `if not cells: break` закрывает полосу, и цикл выходит сам.

ЧТО ИМЕННО ПРОВЕРЯЕТСЯ
    Гоняются НАСТОЯЩИЕ корутины main_parts.launch_gemini / launch_gemma — не
    копия их тела. Порядок вызовов, to_thread, обработка SystemExit при
    исчерпании квоты, разбор ответа, запись в БД и формула паузы — всё
    подлинное. Подменены ровно две вещи, обе снаружи LLM_posts:
      1. селектор полосы — обёрнут счётчиком (и запоминает взятые части);
      2. при --heavy — сид Геммы, см. ниже.
    Сметатель не запускается: его порог SWEEPER_TIMER_MIN = 60 минут, за смоук
    он всё равно не сработал бы ни разу.

ЗАЧЕМ --heavy
    Сид Геммы берёт САМУЮ ЛЁГКУЮ свободную часть (get_small_for_gemma_part,
    ORDER BY tokens_input ASC). Для смоука это худшая возможная выборка: замер
    01.08 показал, что вес промпта в формуле бюджета занижен (1624 против
    реальных 4338), и при честном счёте 517 частей полосы Геммы оказываются
    выше её номинального потолка 13 000. Проверять Гемму на самых мелких
    частях — значит не проверить ровно то, что вызывает сомнения.
    --heavy разворачивает сид в DESC. Ничего, кроме порядка, не меняется:
    предикат полосы (по ЯЧЕЙКЕ), _FREE и with_for_update те же.

ЧЕГО СКРИПТ НЕ ДЕЛАЕТ
    Не отпускает части сам. После осмотра — либо оставить (если разметка
    годная), либо вернуть: --release <id> ... Осмотр — _smoke_check.sql.
"""
import argparse
import asyncio
import sys

from sqlalchemy import select

import constants
from LLM_posts import main_parts, select_parts
from database.db_functions import db_authorpart
from database.models.AuthorPart import AuthorPart
from database.uow import UnitOfWork

TAKEN = {"flash": [], "gemma": []}


# --------------------------------------------------------------------------
# подмены
# --------------------------------------------------------------------------

def limited(fn, band, n):
    """Обёртка селектора: не больше n непустых наборов, взятое — в TAKEN."""
    state = {"calls": 0}

    def wrapper():
        if state["calls"] >= n:
            print(f"  [{band}] лимит смоука {n} исчерпан -> отдаю пустой набор, полоса закроется")
            return []
        parts = fn()
        if parts:
            state["calls"] += 1
            TAKEN[band].extend(p.id for p in parts)
            for p in parts:
                print(f"  [{band}] запрос {state['calls']}/{n}: часть id={p.id} "
                      f"(ячейка {p.author_month_id}, {p.part_no}/{p.part_total}, "
                      f"{p.post_count} постов, {p.tokens_input} in / {p.tokens_output} out)")
        return parts

    return wrapper


def gemma_seed_heaviest(session):
    """Сид Геммы наоборот: самая ТЯЖЁЛАЯ часть в её полосе.

    Дословная копия db_authorpart.get_small_for_gemma_part с одной заменой
    asc() -> desc(). Предикат полосы берётся оттуда же, не переписывается:
    свой вариант молча разошёлся бы с боевым.
    """
    stmt = (select(*db_authorpart._COLS)
            .where(*db_authorpart._FREE,
                   ~db_authorpart._cell_over_gemma(AuthorPart))
            .order_by(AuthorPart.tokens_input.desc())
            .limit(1)
            .with_for_update(skip_locked=True))
    return session.execute(stmt).first()


def disable_pace():
    """Убирает паузу темпа. Ставится ТОЛЬКО в смоуке и печатается громко."""
    real_sleep = asyncio.sleep

    async def no_sleep(delay, *a, **kw):
        if delay > 1:
            print(f"  [--no-pace] пропущена пауза темпа {delay:.0f} с")
            return None
        return await real_sleep(delay, *a, **kw)

    asyncio.sleep = no_sleep


# --------------------------------------------------------------------------
# отчёт
# --------------------------------------------------------------------------

SQL_SUMMARY = """
SELECT ap.id, ap.model, ap.status, ap.retries, ap.post_count,
       coalesce(length(ap.summary), 0)                        AS summary_len,
       CASE WHEN ap.themes IS NULL           THEN 'SQL NULL'
            WHEN ap.themes = 'null'::jsonb   THEN 'JSONB null (!)'
            ELSE jsonb_array_length(ap.themes)::text END      AS themes,
       count(pt.id) FILTER (WHERE pt.tag IS NOT NULL)         AS tagged,
       count(pt.id) FILTER (WHERE pt.tag IS NULL)             AS untagged,
       count(DISTINCT pt.theme)                               AS distinct_themes,
       min(pt.theme)                                          AS theme_min,
       max(pt.theme)                                          AS theme_max
FROM author_part ap
LEFT JOIN post_tag pt ON pt.part_id = ap.id
WHERE ap.id = ANY(:ids)
GROUP BY ap.id, ap.model, ap.status, ap.retries, ap.post_count,
         ap.summary, ap.themes
ORDER BY ap.id
"""


def report(ids):
    if not ids:
        print("\nни одной части не взято — отчитываться не о чем")
        return
    print(f"\n=== ИТОГ ПО {len(ids)} ЧАСТЯМ ===")
    hdr = ("id", "модель", "st", "rt", "постов", "summary", "themes",
           "с тегом", "без тега", "тем", "min", "max")
    print("{:>6} {:<26} {:>3} {:>3} {:>7} {:>8} {:>14} {:>8} {:>9} {:>4} {:>4} {:>4}".format(*hdr))
    with UnitOfWork() as uow:
        from sqlalchemy import text
        for r in uow.session.execute(text(SQL_SUMMARY), {"ids": ids}).all():
            print("{:>6} {:<26} {:>3} {:>3} {:>7} {:>8} {:>14} {:>8} {:>9} {:>4} {:>4} {:>4}".format(
                *[("-" if v is None else str(v)) for v in r]))

    print("\nна что смотреть:")
    print("  st=True и untagged=0            — часть закрыта целиком, это норма")
    print("  themes='JSONB null (!)'         — баг записи, а не отсутствие тем")
    print("  untagged>0 при st=True          — потеря ниже порога "
          f"{constants.LOST_POSTS_PERCENT}%, посмотреть сколько")
    print("  st=False                        — часть забракована, retries вырос")
    print("  min/max темы вне 0..themes-1    — тема из чужого словаря")
    print("\nподробный осмотр: _smoke_check.sql")
    print(f"вернуть в пул:    python -m experiments._smoke_parts --release "
          f"{' '.join(str(i) for i in ids)}")


def release(ids):
    with UnitOfWork() as uow:
        n = sum(db_authorpart.release_part(uow.session, i) for i in ids)
    print(f"отпущено частей: {n} из {len(ids)} ({ids})")


# --------------------------------------------------------------------------

def main():
    ap = argparse.ArgumentParser(description="Смоук раннера по частям")
    ap.add_argument("--band", choices=["flash", "gemma", "both"], default="both")
    ap.add_argument("--n", type=int, default=1, help="запросов на полосу")
    ap.add_argument("--heavy", action="store_true",
                    help="Гемме дать самую тяжёлую часть полосы, а не самую лёгкую")
    ap.add_argument("--no-pace", action="store_true", help="без паузы темпа")
    ap.add_argument("--release", nargs="+", type=int, metavar="ID",
                    help="только отпустить части и выйти")
    args = ap.parse_args()

    if args.release:
        release(args.release)
        return

    if args.heavy:
        print("ВНИМАНИЕ: --heavy, сид Геммы развёрнут в DESC (боевой берёт ASC)")
        db_authorpart.get_small_for_gemma_part = gemma_seed_heaviest
    if args.no_pace:
        print("ВНИМАНИЕ: --no-pace, паузы темпа отключены — сроки прогона не мерить")

    main_parts.get_parts_gemini_giant = limited(
        main_parts.get_parts_gemini_giant, "flash", args.n if args.band != "gemma" else 0)
    main_parts.get_parts_gemma = limited(
        main_parts.get_parts_gemma, "gemma", args.n if args.band != "flash" else 0)

    print(f"смоук: полоса {args.band}, по {args.n} запросу(ов), "
          f"K flash={constants.GEMINI_CELLS_PER_REQUEST} "
          f"gemma={constants.GEMMA_CELLS_PER_REQUEST}")
    print("сметатель не запускается (порог 60 мин, за смоук не сработал бы)\n")

    async def run():
        await asyncio.gather(main_parts.launch_gemini(), main_parts.launch_gemma())

    try:
        asyncio.run(run())
    finally:
        report(TAKEN["flash"] + TAKEN["gemma"])


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    main()
