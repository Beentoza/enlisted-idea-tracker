"""Замер предиката полосы: «по части» (наивный) против «по ячейке» (вариант 3).

    .venv\\Scripts\\python.exe -u -m experiments._band_predicate_probe_2026-07-31

ЗАЧЕМ
    Решение «часть уходит Гемме, только если ВСЯ её ячейка влезает в Гемму»
    принято ради reduce: если части одной ячейки разметили две разные модели,
    имена тем сводятся в одну сводку из двух разных словарей. Цена решения —
    лишние части на flash-lite, то есть лишние сутки критического пути.
    Скрипт эту цену меряет, а не берёт на веру, и заодно проверяет, что
    вариант 3 действительно даёт НОЛЬ смешанных ячеек.

ТОЛЬКО ЧТЕНИЕ
    Нарезку строит тот же build_plan из plan_parts (те же TEMP-таблицы, тот же
    догон по бюджету), результат считается в памяти Postgres и ОТКАТЫВАЕТСЯ.
    В author_part ничего не пишется — скрипт работает и до миграции.
"""
from sqlalchemy import text

from database.factory import engine
import constants
from LLM_posts.plan_parts import build_plan, SQL_PREVIEW_PART, RPD_FLASH, BAND_FLASH

# Полоса ПО ЯЧЕЙКЕ: хоть одна часть не влезла в Гемму — вся ячейка на flash-lite.
# Оконный bool_or, а не GROUP BY: полоса нужна на каждой строке-части.
BAND_FLASH_CELL = (
    f"bool_or(tokens_output > {constants.GEMMA_TOKENS_OUTPUT} "
    f"OR tokens_input > {constants.GEMMA_TOKENS_INPUT}) "
    f"OVER (PARTITION BY author_month_id)"
)


def main():
    conn = engine.connect()
    trans = conn.begin()
    try:
        build_plan(conn)
        conn.execute(text(SQL_PREVIEW_PART))
        conn.execute(text("ANALYZE _pv_part"))

        base = f"""
        SELECT id, author_month_id, post_count, tokens_input, tokens_output,
               ({BAND_FLASH})      AS by_part,
               ({BAND_FLASH_CELL}) AS by_cell
        FROM _pv_part
        """
        conn.execute(text(f"CREATE TEMP TABLE _bands ON COMMIT DROP AS {base}"))
        conn.execute(text("ANALYZE _bands"))

        total, cells = conn.execute(text(
            "SELECT count(*), count(DISTINCT author_month_id) FROM _bands")).one()
        print(f"частей {total}, ячеек {cells}")
        print(f"бюджеты: gemma {constants.GEMMA_TOKENS_INPUT} in / "
              f"{constants.GEMMA_TOKENS_OUTPUT} out; "
              f"gemini {constants.GEMINI_TOKENS_INPUT} in / "
              f"{constants.GEMINI_TOKENS_OUTPUT} out")
        print(f"K: gemini {constants.GEMINI_CELLS_PER_REQUEST}, "
              f"gemma {constants.GEMMA_CELLS_PER_REQUEST}\n")

        print(f"{'предикат':<22} {'flash частей':>13} {'gemma частей':>13} "
              f"{'срок flash':>11} {'смеш. ячеек':>12}")
        for label, col in (("по части (наивный)", "by_part"),
                           ("по ячейке (вариант 3)", "by_cell")):
            f_n, g_n = conn.execute(text(f"""
                SELECT count(*) FILTER (WHERE {col}),
                       count(*) FILTER (WHERE NOT {col}) FROM _bands""")).one()
            # смешанная ячейка = её части попали в ОБЕ полосы
            mixed = conn.execute(text(f"""
                SELECT count(*) FROM (
                    SELECT author_month_id FROM _bands
                    GROUP BY 1 HAVING count(DISTINCT {col}) > 1) q""")).scalar()
            req = -(-f_n // constants.GEMINI_CELLS_PER_REQUEST)
            print(f"{label:<22} {f_n:>13} {g_n:>13} "
                  f"{req / RPD_FLASH:>10.2f}с {mixed:>12}")

        # Что именно вариант 3 переносит на flash-lite: части, которые сами по
        # себе в Гемму влезали, но их ячейка — нет.
        moved, moved_cells = conn.execute(text("""
            SELECT count(*), count(DISTINCT author_month_id)
            FROM _bands WHERE by_cell AND NOT by_part""")).one()
        print(f"\nвариант 3 переносит на flash-lite {moved} частей "
              f"из {moved_cells} ячеек (сами по себе влезали в Гемму)")
        print("обратного переноса быть не может: by_part -> by_cell только вверх,",
              conn.execute(text(
                  "SELECT count(*) FROM _bands WHERE by_part AND NOT by_cell")).scalar())
    finally:
        trans.rollback()
        conn.close()
        print("\nROLLBACK — в базе ничего не изменилось")


if __name__ == "__main__":
    main()
