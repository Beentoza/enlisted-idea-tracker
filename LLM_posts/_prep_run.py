"""Одноразовая подготовка базы к боевому прогону ПО ЧАСТЯМ.

    python -m LLM_posts._prep_run --dry-run   # делает всё и откатывает, файл не пишет
    python -m LLM_posts._prep_run             # одна транзакция, COMMIT в конце
    python -m LLM_posts._prep_run --force     # снять отказ, когда прогон уже начат

ЗАЧЕМ
    В базе лежат следы старых прогонов, и они НИЧЕМ не отличимы от новых:
    в post_tag нет отметки времени, а theme там хранит локальный id темы старой
    ЯЧЕЙКИ, тогда как теперь part_id указывает на ЧАСТЬ. Стартовать поверх —
    значит до конца прогона получать вранье от любого запроса по этим колонкам,
    а при обрыве оставить в базе неразличимую смесь.

ЧТО ДЕЛАЕТ — РОВНО ЧЕТЫРЕ ВЕЩИ, В ЭТОМ ПОРЯДКЕ
    A1  post_tag: tag = NULL, theme = NULL, fit = NULL.
        part_id НЕ трогается — его ставит планировщик, он актуален.
    A2  author_month: отпускает ячейки, застрявшие с прошлого раза
        (model IS NOT NULL), через db_authormonth.release_cell.
    A3  author_month: обнуляет retries там, где он больше нуля.
        release_cell этого не делает (db_authormonth.py:176 — retries не в
        .values()), поэтому отдельным UPDATE.
    A4  снимает базовый снимок author_month: md5 по всем строкам в порядке
        ORDER BY id и выгрузку в CSV.

    Порядок обязателен. A4 идёт ПОСЛЕ A2 и A3: снимок, снятый раньше, вобрал бы
    в базовую линию собственную уборку этого скрипта, и инвариант «раннер по
    частям не изменил ни одной строки author_month» проверял бы не то.

ЧЕГО НЕ ДЕЛАЕТ
    Не трогает author_part и post_tag.part_id (это владение планировщика),
    не трогает theme_source, не чинит три ячейки с themes = 'null'::jsonb —
    они попадают в снимок как есть и обязаны остаться такими же после прогона.

ТРАНЗАКЦИЯ
    Всё одной транзакцией. --dry-run выполняет ТЕ ЖЕ операторы и заканчивается
    явным ROLLBACK, а не «по построению»: обещание «ни строки» держится кодом,
    а напечатанные числа — фактические rowcount, а не оценка. Единственная
    разница режимов — CSV: в dry-run он прогоняется через COPY и считается,
    но на диск не ложится (файл транзакцией не откатывается).

ОЖИДАНИЯ
    Числа EXPECT — замер 31.07 на ДОМАШНЕЙ базе. Расхождение печатается, но
    НЕ валит скрипт: это дата замера, а не инвариант, и базы дома и на VPS
    живут своей жизнью. Разбирается расхождение глазами, по печати.
"""
import argparse
import sys
from datetime import date
from pathlib import Path

from sqlalchemy import text

from database.factory import SessionLocal
from database.db_functions.db_authormonth import release_cell

# Корень репозитория: CSV кладём рядом с проектом, имя закрыто .gitignore.
PROJECT_ROOT = Path(__file__).resolve().parent.parent

# Замер 31.07 на домашней базе. Смотреть, а не сверять автоматом — см. докстринг.
EXPECT = {
    "tag": 6101,
    "theme": 2516,
    "fit": 2516,
    "cells_with_model": 46,
    "cells_retries": 3,
}

# Колонки снимка перечислены ЯВНО, а не через *: миграция, добавившая колонку,
# иначе молча поменяла бы форму CSV, и сравнение «до/после» поехало бы.
BASELINE_COLS = ("id, author_id, created_at, year_month, post_count, char_sum, "
                 "tokens_input, tokens_output, model, status, retries, summary, themes")

# md5 берётся с ЦЕЛОЙ строки (am::text), а не с перечисленных колонок: снимок
# обязан ловить и то, что добавят в таблицу после него. Печатается вместе с
# запросом, чтобы после прогона его можно было повторить одним psql, без скрипта.
SQL_MD5 = """
SELECT count(*), md5(string_agg(am::text, E'\\n' ORDER BY am.id))
FROM author_month am
"""

SQL_COPY = ("COPY (SELECT {cols} FROM author_month ORDER BY id) "
            "TO STDOUT WITH (FORMAT csv, HEADER true)").format(cols=BASELINE_COLS)


def mark(got, want):
    return "OK" if got == want else "РАСХОЖДЕНИЕ"


def regclass(session, name):
    return session.execute(
        text("SELECT to_regclass(:n)"), {"n": f"public.{name}"}).scalar()


# --------------------------------------------------------------------------
# состояние до
# --------------------------------------------------------------------------

def state_before(session):
    print("=== СОСТОЯНИЕ ДО ===")
    r = session.execute(text("""
        SELECT count(*), sum(post_count),
               count(*) FILTER (WHERE model IS NOT NULL),
               count(*) FILTER (WHERE status IS NOT NULL),
               count(*) FILTER (WHERE retries > 0),
               count(*) FILTER (WHERE summary IS NOT NULL),
               count(*) FILTER (WHERE themes IS NOT NULL),
               count(*) FILTER (WHERE themes = 'null'::jsonb),
               count(*) FILTER (WHERE created_at IS NOT NULL)
        FROM author_month""")).one()
    print(f"  author_month: {r[0]} ячеек, {r[1]} постов")
    print(f"    model IS NOT NULL {r[2]:>5}   (ожидалось {EXPECT['cells_with_model']}) "
          f"[{mark(r[2], EXPECT['cells_with_model'])}]")
    print(f"    status IS NOT NULL{r[3]:>5}")
    print(f"    retries > 0       {r[4]:>5}   (ожидалось {EXPECT['cells_retries']}) "
          f"[{mark(r[4], EXPECT['cells_retries'])}]")
    print(f"    summary           {r[5]:>5}, themes {r[6]}, created_at {r[8]}")
    print(f"    themes = 'null'::jsonb {r[7]} — следы release_cell до того, как "
          f"там появился null(). Отдельно скрипт их НЕ чинит: выправятся только "
          f"те, что попадут под A2 (model IS NOT NULL)")

    # кто именно застрял: по model видно, каким проходом
    rows = session.execute(text("""
        SELECT model, count(*) FROM author_month
        WHERE model IS NOT NULL GROUP BY 1 ORDER BY 2 DESC""")).all()
    for m, n in rows:
        print(f"    застряло под model={m!r}: {n}")

    print()
    if regclass(session, "author_part"):
        r = session.execute(text("""
            SELECT count(*), count(*) FILTER (WHERE part_id IS NOT NULL),
                   count(*) FILTER (WHERE tag IS NOT NULL),
                   count(*) FILTER (WHERE theme IS NOT NULL),
                   count(*) FILTER (WHERE fit IS NOT NULL)
            FROM post_tag""")).one()
        print(f"  post_tag: {r[0]} строк, part_id проставлен {r[1]}")
        idx = ("tag", "theme", "fit")
        for i, name in enumerate(idx, start=2):
            print(f"    {name:<6}{r[i]:>6}   (ожидалось {EXPECT[name]}) "
                  f"[{mark(r[i], EXPECT[name])}]")
        r = session.execute(text("""
            SELECT count(*), count(*) FILTER (WHERE model IS NOT NULL),
                   count(*) FILTER (WHERE status IS NOT NULL)
            FROM author_part""")).one()
        print(f"  author_part: {r[0]} строк, с model {r[1]}, со status {r[2]}")
        print(f"  theme_source: "
              f"{session.execute(text('SELECT count(*) FROM theme_source')).scalar()} строк")
    else:
        r = session.execute(text("""
            SELECT count(*), count(*) FILTER (WHERE tag IS NOT NULL),
                   count(*) FILTER (WHERE theme IS NOT NULL),
                   count(*) FILTER (WHERE fit IS NOT NULL)
            FROM post_tag""")).one()
        print(f"  post_tag: {r[0]} строк")
        for i, name in enumerate(("tag", "theme", "fit"), start=1):
            print(f"    {name:<6}{r[i]:>6}   (ожидалось {EXPECT[name]}) "
                  f"[{mark(r[i], EXPECT[name])}]")
        print("  author_part: таблицы нет — миграция 7e3a91c4d2b8 не накачена")


def guard(session, force):
    """Отказ подготовиться поверх начатого прогона.

    A1 стирает tag/theme/fit у ВСЕГО корпуса. Если раннер уже что-то разметил
    или сейчас держит часть, это стирание уничтожит живой результат, а часть с
    model IS NOT NULL останется застолблённой поверх пустой разметки.
    """
    if not regclass(session, "author_part"):
        return
    r = session.execute(text("""
        SELECT count(*) FILTER (WHERE model IS NOT NULL),
               count(*) FILTER (WHERE status IS NOT NULL)
        FROM author_part""")).one()
    themes = session.execute(text("SELECT count(*) FROM theme_source")).scalar()
    if (r[0] or r[1]) and not force:
        print(f"\nОТКАЗ: прогон по частям уже начат — {r[0]} частей с model, "
              f"{r[1]} со status.\n"
              f"       A1 стёр бы их разметку. Сначала верните части в пул "
              f"(release_part) либо запустите с --force.")
        sys.exit(2)
    if themes and not force:
        print(f"\nОТКАЗ: theme_source содержит {themes} строк — они ссылаются на "
              f"post_tag.theme, который A1 обнулит.\n"
              f"       Либо чистите theme_source, либо --force.")
        sys.exit(2)
    if force and (r[0] or r[1] or themes):
        print(f"\n--force: отказ снят вручную (частей с model {r[0]}, "
              f"со status {r[1]}, theme_source {themes}).")


# --------------------------------------------------------------------------
# A1 - A4
# --------------------------------------------------------------------------

def a1_clear_post_tag(session):
    """Стирает разметку. part_id не трогается.

    WHERE по объединению трёх колонок, а не голый UPDATE по всей таблице: голый
    переписал бы все 818 306 строк ради 6 101 нужной (новая версия каждой строки,
    распухание таблицы и индексов). Результат тот же до строки — колонки и так
    уже NULL там, где условие ложно.
    """
    print("\n=== A1: post_tag.tag / theme / fit -> NULL ===")
    n = session.execute(text("""
        UPDATE post_tag SET tag = NULL, theme = NULL, fit = NULL
        WHERE tag IS NOT NULL OR theme IS NOT NULL OR fit IS NOT NULL""")).rowcount
    print(f"  затронуто строк: {n}")
    left = session.execute(text("""
        SELECT count(*) FROM post_tag
        WHERE tag IS NOT NULL OR theme IS NOT NULL OR fit IS NOT NULL""")).scalar()
    print(f"  осталось размеченных: {left}  [{mark(left, 0)}]")
    return n


def a2_release_cells(session):
    """Отпускает застрявшие ячейки ТОЛЬКО через release_cell.

    Свой UPDATE сюда писать нельзя: release_cell ставит themes = null()
    (SQL NULL), а не питоновский None, который SQLAlchemy для JSONB кладёт как
    JSON-значение 'null'. Такую строку предикат `themes IS NULL` не видит —
    в базе уже лежат три штуки, испорченные ровно так.
    """
    print("\n=== A2: release_cell для ячеек с model IS NOT NULL ===")
    ids = [r[0] for r in session.execute(text(
        "SELECT id FROM author_month WHERE model IS NOT NULL ORDER BY id")).all()]
    print(f"  ячеек к отпуску: {len(ids)}  (ожидалось "
          f"{EXPECT['cells_with_model']}) [{mark(len(ids), EXPECT['cells_with_model'])}]")
    released = sum(release_cell(session, cell_id) for cell_id in ids)
    print(f"  release_cell вернула rowcount суммарно: {released}")
    left = session.execute(text(
        "SELECT count(*) FROM author_month WHERE model IS NOT NULL")).scalar()
    print(f"  осталось с model: {left}  [{mark(left, 0)}]")
    if ids:
        head = ", ".join(str(i) for i in ids[:20])
        print(f"  id: {head}{' ...' if len(ids) > 20 else ''}")
    return released


def a3_reset_retries(session):
    """Обнуляет retries. release_cell его сознательно не трогает: освобождение —
    не отмена попытки (db_authorpart.release_part:256 объясняет то же правило).
    Здесь обнулять НАДО: старые попытки считались по ячейкам, а прогон идёт по
    частям, и счётчик из другой единицы работы к нему не относится."""
    print("\n=== A3: author_month.retries -> 0 ===")
    ids = [r[0] for r in session.execute(text(
        "SELECT id FROM author_month WHERE retries > 0 ORDER BY id")).all()]
    print(f"  ячеек с retries > 0: {len(ids)}  (ожидалось "
          f"{EXPECT['cells_retries']}) [{mark(len(ids), EXPECT['cells_retries'])}] "
          f"{ids if ids else ''}")
    n = session.execute(text(
        "UPDATE author_month SET retries = 0 WHERE retries > 0")).rowcount
    print(f"  обнулено: {n}")
    left = session.execute(text(
        "SELECT count(*) FROM author_month WHERE retries > 0")).scalar()
    print(f"  осталось с retries > 0: {left}  [{mark(left, 0)}]")
    return n


def a4_baseline(session, path):
    """Снимок author_month: md5 + CSV. path=None — режим dry-run, файл не пишется.

    COPY идёт по ТОМУ ЖЕ соединению, что и вся транзакция, поэтому видит уже
    сделанную уборку. Файл при этом лежит вне транзакции: пишем его до commit,
    а если commit не случится, вызывающий обязан файл удалить.
    """
    print("\n=== A4: базовый снимок author_month ===")

    rows, digest = session.execute(text(SQL_MD5)).one()
    print(f"  строк: {rows}")
    print(f"  md5:   {digest}")
    print("  повторить после прогона:")
    print("    SET timezone='Europe/Moscow'; SET DateStyle='ISO, DMY';")
    print("    SELECT md5(string_agg(am::text, E'\\n' ORDER BY am.id)) "
          "FROM author_month am;")

    # чистота базовой линии: после A2/A3 ни одна ячейка не должна быть занята
    dirty = session.execute(text("""
        SELECT count(*) FROM author_month
        WHERE model IS NOT NULL OR status IS NOT NULL OR retries > 0
           OR created_at IS NOT NULL OR summary IS NOT NULL""")).scalar()
    print(f"  ячеек не в исходном состоянии: {dirty}  [{mark(dirty, 0)}]")
    bad_json = session.execute(text(
        "SELECT count(*) FROM author_month WHERE themes = 'null'::jsonb")).scalar()
    print(f"  themes = 'null'::jsonb: {bad_json} (уже после A2) — столько вошло "
          f"в снимок, столько же обязано остаться после прогона")

    raw = session.connection().connection
    n_bytes, n_lines = 0, 0
    out = open(path, "wb") if path else None
    try:
        with raw.cursor() as cur:
            with cur.copy(SQL_COPY) as copy:
                for chunk in copy:
                    b = bytes(chunk)
                    n_bytes += len(b)
                    n_lines += b.count(b"\n")
                    if out:
                        out.write(b)
    finally:
        if out:
            out.close()

    if path:
        print(f"  CSV: {path} — {n_lines} строк с заголовком, {n_bytes} байт")
    else:
        print(f"  CSV: прогнан через COPY, {n_lines} строк с заголовком, "
              f"{n_bytes} байт — в dry-run на диск НЕ записан")
    return digest


# --------------------------------------------------------------------------

def main():
    ap = argparse.ArgumentParser(
        description="Подготовка базы к прогону по частям: чистка разметки, "
                    "отпуск застрявших ячеек, базовый снимок author_month")
    ap.add_argument("--dry-run", action="store_true",
                    help="выполнить всё и откатить; CSV на диск не писать")
    ap.add_argument("--force", action="store_true",
                    help="подготовиться поверх начатого прогона (стирает его разметку)")
    args = ap.parse_args()

    csv_path = None if args.dry_run else (
        PROJECT_ROOT / f"_baseline_author_month_{date.today().isoformat()}.csv")
    if csv_path and csv_path.exists():
        print(f"ОТКАЗ: {csv_path.name} уже существует. Базовый снимок за сегодня "
              f"снят — перезаписывать его вслепую нельзя.")
        sys.exit(2)

    session = SessionLocal()
    committed = False
    try:
        # Часовой пояс и формат дат фиксируем ЯВНО: и md5, и CSV печатают
        # created_at/year_month текстом, и другая настройка сервера дала бы другой
        # снимок на тех же данных. Дома и на VPS результат обязан совпасть.
        session.execute(text("SET LOCAL timezone = 'Europe/Moscow'"))
        session.execute(text("SET LOCAL DateStyle = 'ISO, DMY'"))

        state_before(session)
        guard(session, args.force)

        a1_clear_post_tag(session)
        a2_release_cells(session)
        a3_reset_retries(session)
        a4_baseline(session, csv_path)

        if args.dry_run:
            session.rollback()
            print("\nDRY-RUN: в базу не записано ни строки (ROLLBACK), "
                  "файл не создан.")
            return

        session.commit()
        committed = True
        print(f"\nCOMMIT. База подготовлена, снимок в {csv_path.name}.")
    except BaseException:
        # Файл создан ДО commit и транзакцией не откатывается — убираем руками,
        # иначе рядом с проектом останется снимок состояния, которого нет в базе.
        if csv_path and csv_path.exists() and not committed:
            csv_path.unlink()
            print(f"\nснимок {csv_path.name} удалён: транзакция не закоммичена")
        raise
    finally:
        if not committed:
            session.rollback()
        session.close()


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    main()
