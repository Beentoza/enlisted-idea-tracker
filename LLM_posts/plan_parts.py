"""Одноразовый планировщик частей: режет корпус на единицы работы по 300 постов.

    python -m LLM_posts.plan_parts --dry-run    # считает всё, НЕ пишет ни строки
    python -m LLM_posts.plan_parts              # заполняет author_part и post_tag.part_id
    python -m LLM_posts.plan_parts --check      # инварианты по уже заполненной базе
    python -m LLM_posts.plan_parts --force      # перенарезать (только пока model IS NULL)

ЧТО ДЕЛАЕТ
    1. проходит все ячейки author_month, режет каждую на n РАВНЫХ частей размера
       ceil(post_count/n) и пишет строки в author_part;
    2. проставляет post_tag.part_id всем постам корпуса — до старта прогона, одним
       проходом, чтобы инвариант покрытия проверялся заранее, а не на третьи сутки;
    3. считает бюджет каждой части ТОЙ ЖЕ формулой, которой посчитан бюджет ячейки
       (F:\\Useful\\PostgreSQL\\recalc_author_month_tokens.sql) — по этим числам
       работают предикаты полос, своя формула сдвинула бы границу между моделями.

КАК ВЫБИРАЕТСЯ n — ДВА ОГРАНИЧЕНИЯ, НЕ ОДНО
    n = наименьшее число, при котором выполняются ОБА:
        n >= ceil(post_count / 300)                     — рез по постам
        каждая часть влезает в бюджет flash-lite         — рез по бюджету
    Второе не выводится из первого: ceil(post_count/300) смотрит только на посты,
    и ячейка из 276 очень длинных постов не режется вовсе, хотя её вход 60 461 —
    выше GEMINI_TOKENS_INPUT, то есть её не выберет ни один селектор.
    Замкнутой формулы нет: символы по частям ложатся неравномерно, и
    ceil(tokens_input/50000) недобирает. Поэтому догон циклом — он трогает
    единицы ячеек и делает один-два круга.

ЧЕГО НЕ ДЕЛАЕТ
    Не трогает author_month (это замороженный опорный набор), не трогает
    post_tag.tag/theme/fit, не пишет в theme_source (её заполняет reduce),
    не обращается к posts/topics (на VPS они пусты — так задумано).

ПОРЯДОК ПОСТОВ
    ORDER BY created_at, forum_post_id — всегда и везде. Тот же порядок обязан
    отдавать db_post_tag.get_all_topics_by_period, иначе границы поплывут.

ТРАНЗАКЦИЯ
    Всё идёт одной транзакцией. --dry-run и --check завершаются ROLLBACK явно, а не
    «по построению»: обещание «ни одной записи» должно держаться кодом. В рабочем
    режиме инварианты проверяются ДО commit, и провал любого из них откатывает всё.
"""
import argparse
import sys

from sqlalchemy import text

from database.factory import engine
import constants

# Размер части. Решение Кирилла 31.07: 300, не 200 — окно 200 стоит +1.95 суток
# критического пути, а замера потерь на нём нет (замерено W=300 и W=400).
PART_SIZE = 300

# Лимиты моделей — llm-requests/limits.md §5-6. Переехали в constants.py, когда
# раннер начал держать по ним темп: одно значение на план и на бой, иначе оценка
# срока и реальная пауза разъезжаются молча. Здесь только псевдонимы.
RPD_FLASH = constants.RPD_FLASH        # суточный лимит flash-lite, критический путь
TPM_GEMMA = constants.GEMMA_TPM_INPUT  # TPM Геммы; меряет ТОЛЬКО вход (limits.md §6)

# Формула бюджета — дословно из recalc_author_month_tokens.sql (замер 07-23).
#   char/3.267 — чистый текст, +10.46/пост — маркеры [post_id], +1624 — вес промпта
#   28.6/пост  — выход; НЕ трогать вниз, замер только на мелочи занижает вдвое
TOKENS_INPUT_SQL = "round(coalesce(sum(n_chars), 0) / 3.267 + 10.46 * count(*) + 1624)::int"
TOKENS_OUTPUT_SQL = "round(28.6 * count(*) + 172)::int"

# Полоса: что не влезает в бюджет Геммы — идёт flash-lite.
BAND_FLASH = (f"(tokens_output > {constants.GEMMA_TOKENS_OUTPUT} "
              f"OR tokens_input > {constants.GEMMA_TOKENS_INPUT})")

# Часть за бюджетом flash-lite = часть, которую не выберет ни один селектор.
# Пороги ТОЛЬКО из constants — свои числа тут молча сдвинули бы рез.
OVER_BUDGET = (f"(tokens_input >= {constants.GEMINI_TOKENS_INPUT} "
               f"OR tokens_output >= {constants.GEMINI_TOKENS_OUTPUT})")

# Сколько кругов догона по бюджету терпим. На корпусе 07-31 хватает одного;
# кап нужен, чтобы ячейка с одним неразрезаемым постом не крутила цикл вечно.
MAX_BUDGET_ROUNDS = 10


# --------------------------------------------------------------------------
# нарезка
# --------------------------------------------------------------------------

# Нумерация постов внутри ячейки. Считается ОДИН раз: оконная функция по 818k
# строк — самое дорогое здесь, а догон по бюджету меняет только n, не порядок.
SQL_NUM = """
CREATE TEMP TABLE _num ON COMMIT DROP AS
SELECT pt.id                        AS post_tag_id,
       am.id                        AS author_month_id,
       pt.forum_post_id,
       char_length(pt.text_clean)   AS n_chars,
       row_number() OVER (PARTITION BY am.id
                          ORDER BY pt.created_at, pt.forum_post_id) AS rn
FROM post_tag pt
JOIN author_month am
  ON am.author_id  = pt.author_id
 AND am.year_month = date_trunc('month', pt.created_at)::date
"""

# Геометрия реза, по строке на ячейку. part_total ЗДЕСЬ — счётчик догона: он
# стартует с реза по постам и растёт на единицу за круг. В author_part уходит не
# он, а фактическое число групп (см. _part_agg). Части РАВНЫЕ, а не «300 и
# остаток»: ячейка на 308 постов иначе даёт части 300 и 8, и вторая жжёт слот
# RPD ради восьми постов.
SQL_CELL_N = f"""
CREATE TEMP TABLE _cell_n ON COMMIT DROP AS
SELECT am.id AS author_month_id,
       am.post_count,
       n.part_total,
       ceil(am.post_count::numeric / n.part_total)::int AS chunk
FROM author_month am
CROSS JOIN LATERAL (
    SELECT GREATEST(ceil(am.post_count::numeric / {PART_SIZE})::int, 1) AS part_total
) n
"""

SQL_AGG = f"""
CREATE TEMP TABLE _part_agg ON COMMIT DROP AS
SELECT n.author_month_id,
       -- part_total = ФАКТИЧЕСКОЕ число групп ячейки, а не счётчик догона из
       -- _cell_n: окно считается после GROUP BY, поэтому колонка истинна по
       -- построению. Счётчик врал бы, когда ceil(P / ceil(P/n)) < n (P=9, n=4
       -- даёт 3 группы при счётчике 4), а по этой колонке reduce собирает месяц.
       count(*) OVER (PARTITION BY n.author_month_id)::int AS part_total,
       ceil(n.rn::numeric / c.chunk)::int AS part_no,
       count(*)::int          AS post_count,
       -- границы для аудита и перевывода: наименьший и наибольший forum_post_id
       -- части. Именно min/max, а не «первый и последний по порядку» —
       -- forum_post_id внутри ячейки не строго растёт с created_at (27 инверсий
       -- на корпус). Сборка постов идёт по part_id, эти две колонки никто не
       -- читает в рантайме.
       min(n.forum_post_id)   AS min_post_id,
       max(n.forum_post_id)   AS max_post_id,
       {TOKENS_INPUT_SQL}  AS tokens_input,
       {TOKENS_OUTPUT_SQL} AS tokens_output
FROM _num n
JOIN _cell_n c ON c.author_month_id = n.author_month_id
GROUP BY 1, 3
"""

# Догон: ячейке, у которой хоть одна часть за бюджетом, добавляем часть.
# part_total < post_count — предохранитель: резать мельче одного поста нельзя.
SQL_BUMP = f"""
UPDATE _cell_n c
SET part_total = c.part_total + 1,
    chunk      = ceil(c.post_count::numeric / (c.part_total + 1))::int
WHERE c.part_total < c.post_count
  AND c.author_month_id IN (
        SELECT author_month_id FROM _part_agg WHERE {OVER_BUDGET})
"""

# Пост -> часть. Та же пара (_num, _cell_n) и то же выражение, что в агрегате,
# поэтому разбиение у бюджета и у part_id физически одно.
SQL_ASSIGN = """
CREATE TEMP TABLE _part_asg ON COMMIT DROP AS
SELECT n.post_tag_id,
       n.author_month_id,
       ceil(n.rn::numeric / c.chunk)::int AS part_no
FROM _num n
JOIN _cell_n c ON c.author_month_id = n.author_month_id
"""

# Предпросмотр для --dry-run: те же данные в форме author_part / post_tag,
# чтобы проверки и отчёт были ОДНИМ кодом для плана и для факта.
SQL_PREVIEW_PART = """
CREATE TEMP TABLE _pv_part ON COMMIT DROP AS
SELECT (row_number() OVER (ORDER BY author_month_id, part_no))::int AS id,
       author_month_id, part_no, part_total, post_count,
       min_post_id, max_post_id, tokens_input, tokens_output
FROM _part_agg
"""

# LEFT JOIN, а не INNER: пост, не попавший ни в одну часть, обязан остаться
# видимым с part_id IS NULL — иначе проверка 2 в dry-run ничего не проверяет.
SQL_PREVIEW_POST = """
CREATE TEMP TABLE _pv_post_tag ON COMMIT DROP AS
SELECT pt.id, pt.forum_post_id, p.id AS part_id
FROM post_tag pt
LEFT JOIN _part_asg a ON a.post_tag_id = pt.id
LEFT JOIN _pv_part  p ON p.author_month_id = a.author_month_id
                     AND p.part_no         = a.part_no
"""

SQL_INSERT = """
INSERT INTO author_part (author_month_id, part_no, part_total, min_post_id,
                         max_post_id, post_count, tokens_input, tokens_output)
SELECT author_month_id, part_no, part_total, min_post_id,
       max_post_id, post_count, tokens_input, tokens_output
FROM _part_agg
ORDER BY author_month_id, part_no
"""

SQL_SET_PART_ID = """
UPDATE post_tag pt
SET part_id = ap.id
FROM _part_asg a
JOIN author_part ap ON ap.author_month_id = a.author_month_id
                   AND ap.part_no         = a.part_no
WHERE pt.id = a.post_tag_id
"""


# --------------------------------------------------------------------------
# инварианты
# --------------------------------------------------------------------------
# expect=0  — обязаны быть нулём, иначе прогон стартовать нельзя
# expect=None — информационная, печатается и не валит

CHECKS = [
    # Второе условие (count(*) = part_total) с тех пор, как part_total берётся
    # окном по _part_agg, — тавтология, и это осознанно: цена за колонку,
    # истинную по построению. Первое (sum(post_count) = am.post_count) сверяется
    # с author_month, независимым источником, и остаётся настоящим. Расхождение
    # геометрии теперь всплывает в проверке 5: если групп меньше, чем хотел
    # догон, часть за бюджетом никуда не делась.
    ("1  части покрывают ячейку ровно и без пересечений", 0, """
        SELECT count(*) FROM (
            SELECT p.author_month_id
            FROM {part} p JOIN author_month am ON am.id = p.author_month_id
            GROUP BY p.author_month_id, am.post_count
            HAVING sum(p.post_count) <> am.post_count
                OR count(*) <> max(p.part_total)
        ) t"""),

    ("1b ни одна ячейка не осталась без части", 0, """
        SELECT count(*) FROM author_month am
        WHERE NOT EXISTS (SELECT 1 FROM {part} p WHERE p.author_month_id = am.id)"""),

    ("2  ни один пост не остался без части", 0, """
        SELECT count(*) FROM {post} WHERE part_id IS NULL"""),

    ("3  бюджет одночастной ячейки = бюджету ячейки, до токена", 0, """
        SELECT count(*) FROM {part} p
        JOIN author_month am ON am.id = p.author_month_id
        WHERE p.part_total = 1
          AND (p.tokens_input  <> am.tokens_input
            OR p.tokens_output <> am.tokens_output
            OR p.post_count    <> am.post_count)"""),

    ("4  нумерация в диапазоне, пустых частей нет", 0, """
        SELECT count(*) FROM {part}
        WHERE part_no < 1 OR part_no > part_total
           OR part_total < 1 OR post_count < 1"""),

    ("5  части за бюджетом flash-lite (не выберет ни один селектор)", 0, f"""
        SELECT count(*) FROM {{part}} WHERE {OVER_BUDGET}"""),

    ("6  части ячейки с пересекающимися диапазонами id (справочно)", None, """
        SELECT count(*) FROM {part} a
        JOIN {part} b ON b.author_month_id = a.author_month_id
                     AND b.part_no > a.part_no
        WHERE a.max_post_id >= b.min_post_id
          AND b.max_post_id >= a.min_post_id"""),
]


def run_checks(conn, part_rel, post_rel):
    """Гоняет инварианты по паре отношений (план или факт). True = можно стартовать."""
    print(f"\n=== ИНВАРИАНТЫ ({part_rel} / {post_rel}) ===")
    ok = True
    for title, expect, sql in CHECKS:
        got = conn.execute(text(sql.format(part=part_rel, post=post_rel))).scalar()
        if expect is None:
            mark = "info"
        elif got == expect:
            mark = "OK"
        else:
            mark = "ПРОВАЛ"
            ok = False
        print(f"  [{mark:>6}] {title:<58} = {got}")

    # 6 не валит прогон, но обязана быть объяснена: сборка постов идёт по part_id,
    # диапазоны id — только для аудита. Печатаем виновных поимённо.
    rows = conn.execute(text("""
        SELECT a.author_month_id, a.part_no, a.min_post_id, a.max_post_id,
               b.part_no, b.min_post_id, b.max_post_id
        FROM {part} a
        JOIN {part} b ON b.author_month_id = a.author_month_id
                     AND b.part_no > a.part_no
        WHERE a.max_post_id >= b.min_post_id
          AND b.max_post_id >= a.min_post_id
        ORDER BY 1, 2 LIMIT 20""".format(part=part_rel))).all()
    for r in rows:
        print(f"         ячейка {r[0]}: часть {r[1]} [{r[2]}..{r[3]}] "
              f"пересекается с частью {r[4]} [{r[5]}..{r[6]}]")
    return ok


# --------------------------------------------------------------------------
# отчёт
# --------------------------------------------------------------------------

def report(conn, part_rel):
    print(f"\n=== ЧИСЛА НАРЕЗКИ ({part_rel}) ===")
    print(f"рез: <= {PART_SIZE} постов И в бюджет flash-lite | полоса: {BAND_FLASH}")
    print(f"бюджеты: gemini {constants.GEMINI_TOKENS_INPUT} in / "
          f"{constants.GEMINI_TOKENS_OUTPUT} out, K={constants.GEMINI_CELLS_PER_REQUEST}; "
          f"gemma {constants.GEMMA_TOKENS_INPUT} in / {constants.GEMMA_TOKENS_OUTPUT} out, "
          f"K={constants.GEMMA_CELLS_PER_REQUEST}")

    total = conn.execute(text(
        f"SELECT count(*), count(DISTINCT author_month_id), sum(post_count) FROM {part_rel}")).one()
    print(f"\nчастей всего {total[0]}, ячеек {total[1]}, постов {total[2]}")

    print("\nчастей на ячейку:")
    for r in conn.execute(text(f"""
            SELECT part_total, count(DISTINCT author_month_id), count(*)
            FROM {part_rel} GROUP BY 1 ORDER BY 1""")):
        print(f"  {r[0]:>2} -> ячеек {r[1]:>5}, частей {r[2]:>5}")

    print("\nполосы:")
    bands = {}
    for r in conn.execute(text(f"""
            SELECT CASE WHEN {BAND_FLASH} THEN 'flash' ELSE 'gemma' END AS band,
                   count(*), sum(post_count), sum(tokens_input), sum(tokens_output)
            FROM {part_rel} GROUP BY 1 ORDER BY 1""")):
        bands[r[0]] = r
        print(f"  {r[0]:<6} частей {r[1]:>5}, постов {r[2]:>7}, "
              f"вход {r[3]:>10}, выход {r[4]:>10}")

    print("\nзапросы и срок:")
    if "flash" in bands:
        n = bands["flash"][1]
        req = -(-n // constants.GEMINI_CELLS_PER_REQUEST)
        print(f"  flash-lite: {req} запросов при K={constants.GEMINI_CELLS_PER_REQUEST}, "
              f"{req / RPD_FLASH:.2f} суток при RPD {RPD_FLASH}")
    if "gemma" in bands:
        n, tin = bands["gemma"][1], bands["gemma"][3]
        req = -(-n // constants.GEMMA_CELLS_PER_REQUEST)
        print(f"  gemma:      {req} запросов при K={constants.GEMMA_CELLS_PER_REQUEST}, "
              f"{tin / TPM_GEMMA / 60:.1f} ч по входу при TPM {TPM_GEMMA} "
              f"(TPM меряет только вход)")

    # После реза по бюджету список обязан быть пустым — это проверка 5.
    # Если тут что-то есть, часть не выберет ни один селектор.
    print("\nчасти за бюджетом flash-lite (не выберет ни один селектор):")
    rows = conn.execute(text(f"""
        SELECT author_month_id, part_no, part_total, post_count, tokens_input, tokens_output
        FROM {part_rel} WHERE {OVER_BUDGET}
        ORDER BY tokens_input DESC""")).all()
    if not rows:
        print("  нет")
    for r in rows:
        print(f"  ячейка {r[0]}, часть {r[1]}/{r[2]}: {r[3]} постов, "
              f"{r[4]} in / {r[5]} out")

    # Ячейки, которым бюджет добавил частей сверх реза по постам — их видно
    # только тут, и именно они должны совпасть между машинами.
    print("\nячейки, дорезанные по бюджету (сверх ceil(post_count/%d)):" % PART_SIZE)
    rows = conn.execute(text(f"""
        SELECT p.author_month_id, max(p.part_total),
               ceil(am.post_count::numeric / {PART_SIZE})::int, am.post_count,
               max(p.tokens_input)
        FROM {part_rel} p JOIN author_month am ON am.id = p.author_month_id
        GROUP BY p.author_month_id, am.post_count
        HAVING max(p.part_total) > GREATEST(ceil(am.post_count::numeric / {PART_SIZE})::int, 1)
        ORDER BY 1""")).all()
    if not rows:
        print("  нет")
    for r in rows:
        print(f"  ячейка {r[0]}: {r[3]} постов, рез по постам дал бы {max(r[2], 1)}, "
              f"стало {r[1]} частей, max вход {r[4]}")


def migrated(conn):
    """Накачена ли ревизия 7e3a91c4d2b8. --dry-run обязан работать и до неё:
    он считает от author_month и post_tag, новые таблицы ему не нужны."""
    return conn.execute(text("SELECT to_regclass('public.author_part')")).scalar() is not None


def state_before(conn):
    print("=== СОСТОЯНИЕ ДО ===")
    r = conn.execute(text("""
        SELECT count(*), sum(post_count),
               count(*) FILTER (WHERE model IS NOT NULL),
               count(*) FILTER (WHERE retries > 0)
        FROM author_month""")).one()
    print(f"  author_month: {r[0]} ячеек, {r[1]} постов, "
          f"model IS NOT NULL {r[2]}, retries>0 {r[3]}")
    if migrated(conn):
        r = conn.execute(text("""
            SELECT count(*), count(*) FILTER (WHERE part_id IS NOT NULL),
                   count(*) FILTER (WHERE tag IS NOT NULL),
                   count(*) FILTER (WHERE theme IS NOT NULL)
            FROM post_tag""")).one()
        print(f"  post_tag:     {r[0]} строк, part_id проставлен {r[1]}, "
              f"tag {r[2]}, theme {r[3]}")
        r = conn.execute(text("""
            SELECT count(*), count(*) FILTER (WHERE model IS NOT NULL) FROM author_part""")).one()
        print(f"  author_part:  {r[0]} строк, из них с model {r[1]}")
        print(f"  theme_source: "
              f"{conn.execute(text('SELECT count(*) FROM theme_source')).scalar()} строк")
    else:
        r = conn.execute(text("""
            SELECT count(*), count(*) FILTER (WHERE tag IS NOT NULL),
                   count(*) FILTER (WHERE theme IS NOT NULL)
            FROM post_tag""")).one()
        print(f"  post_tag:     {r[0]} строк, tag {r[1]}, theme {r[2]}")
        print("  author_part:  таблицы нет — миграция 7e3a91c4d2b8 не накачена")

    for r in conn.execute(text("""
            SELECT CASE WHEN {band} THEN 'flash' ELSE 'gemma' END AS band,
                   count(*), sum(post_count)
            FROM author_month GROUP BY 1 ORDER BY 1""".format(band=BAND_FLASH))):
        print(f"  полоса {r[0]:<6} ячеек {r[1]:>5}, постов {r[2]:>7}")


# --------------------------------------------------------------------------
# режимы
# --------------------------------------------------------------------------

def build_plan(conn):
    """Нумерует посты, затем догоняет n до бюджета. Оставляет _part_agg и _part_asg."""
    conn.execute(text(SQL_NUM))
    conn.execute(text("ANALYZE _num"))
    conn.execute(text(SQL_CELL_N))
    conn.execute(text("ANALYZE _cell_n"))

    for round_no in range(1, MAX_BUDGET_ROUNDS + 1):
        conn.execute(text("DROP TABLE IF EXISTS _part_agg"))
        conn.execute(text(SQL_AGG))
        conn.execute(text("ANALYZE _part_agg"))

        over = conn.execute(text(
            f"SELECT count(*) FROM _part_agg WHERE {OVER_BUDGET}")).scalar()
        if over == 0:
            if round_no > 1:
                print(f"  рез по бюджету: сошёлся, кругов догона {round_no - 1}")
            break

        bumped = conn.execute(text(SQL_BUMP)).rowcount
        cells = conn.execute(text(f"""
            SELECT string_agg(DISTINCT author_month_id::text, ', ' ORDER BY author_month_id::text)
            FROM _part_agg WHERE {OVER_BUDGET}""")).scalar()
        print(f"  рез по бюджету, круг {round_no}: {over} частей за бюджетом "
              f"(ячейки {cells}), догоняю {bumped}")
        if bumped == 0:
            # Ячейка упёрлась в part_total = post_count: часть уже равна одному
            # посту, а он всё ещё за бюджетом. Резать дальше нечем — это ловит
            # проверка 5, и разбираться с этим надо потолком входа, а не резом.
            print("  ...резать дальше нечем, часть = один пост")
            break
    else:
        print(f"  рез по бюджету: не сошёлся за {MAX_BUDGET_ROUNDS} кругов")

    conn.execute(text(SQL_ASSIGN))
    conn.execute(text("ANALYZE _part_asg"))


def guard_rewrite(conn, force):
    """Отказывается перенарезать по живому. Возвращает True, если надо чистить."""
    existing = conn.execute(text("SELECT count(*) FROM author_part")).scalar()
    if existing == 0:
        return False
    if not force:
        print(f"\nОТКАЗ: author_part уже содержит {existing} строк. "
              f"Повторная нарезка без --force запрещена.")
        sys.exit(2)

    taken = conn.execute(text(
        "SELECT count(*) FROM author_part WHERE model IS NOT NULL")).scalar()
    if taken:
        print(f"\nОТКАЗ: --force запрещён, {taken} частей уже взяты моделью "
              f"(model IS NOT NULL). Перенарезка осиротит проставленные теги.")
        sys.exit(2)
    themes = conn.execute(text("SELECT count(*) FROM theme_source")).scalar()
    if themes:
        print(f"\nОТКАЗ: --force запрещён, theme_source содержит {themes} строк — "
              f"они ссылаются на part_id, который перенарезка уничтожит.")
        sys.exit(2)
    return True


def main():
    ap = argparse.ArgumentParser(description="Нарезка корпуса на части по 300 постов")
    ap.add_argument("--dry-run", action="store_true",
                    help="посчитать и напечатать всё, не записав ни строки")
    ap.add_argument("--check", action="store_true",
                    help="прогнать инварианты по уже заполненной базе")
    ap.add_argument("--force", action="store_true",
                    help="перезаполнить author_part (только пока model IS NULL везде)")
    args = ap.parse_args()

    if args.dry_run and args.check:
        ap.error("--dry-run и --check вместе бессмысленны: первый смотрит план, второй факт")

    conn = engine.connect()
    trans = conn.begin()
    committed = False
    try:
        # Часовой пояс фиксируем ЯВНО: привязка поста к ячейке идёт через
        # date_trunc('month', created_at), и другой TZ на сервере даст другую
        # раскладку по месяцам. Дома и на VPS результат обязан совпасть.
        conn.execute(text("SET LOCAL timezone = 'Europe/Moscow'"))

        state_before(conn)

        if not args.dry_run and not migrated(conn):
            print("\nОТКАЗ: миграция 7e3a91c4d2b8 не накачена — таблицы author_part нет.\n"
                  "       Сначала: python -m alembic upgrade head")
            sys.exit(2)

        if args.check:
            if conn.execute(text("SELECT count(*) FROM author_part")).scalar() == 0:
                print("\nauthor_part пуста — проверять нечего. Сначала плановик.")
                sys.exit(2)
            report(conn, "author_part")
            ok = run_checks(conn, "author_part", "post_tag")
            print("\nИТОГ: " + ("инварианты держатся" if ok else "ЕСТЬ ПРОВАЛЫ, стартовать нельзя"))
            sys.exit(0 if ok else 1)

        # Отказ проверяем ДО нарезки: считать минуту, чтобы потом сказать «нельзя» —
        # это способ приучить руку к --force.
        purge = guard_rewrite(conn, args.force) if not args.dry_run else False

        print("\nсчитаю нарезку...")
        build_plan(conn)

        if args.dry_run:
            conn.execute(text(SQL_PREVIEW_PART))
            conn.execute(text("ANALYZE _pv_part"))
            conn.execute(text(SQL_PREVIEW_POST))
            conn.execute(text("ANALYZE _pv_post_tag"))
            report(conn, "_pv_part")
            ok = run_checks(conn, "_pv_part", "_pv_post_tag")
            print("\nDRY-RUN: в базу не записано ни строки (ROLLBACK).")
            print("ИТОГ: " + ("план чист" if ok else "В ПЛАНЕ ПРОВАЛЫ"))
            sys.exit(0 if ok else 1)

        # ---- рабочий режим ----
        if purge:
            n = conn.execute(text(
                "UPDATE post_tag SET part_id = NULL WHERE part_id IS NOT NULL")).rowcount
            print(f"  --force: снял part_id с {n} строк post_tag")
            n = conn.execute(text("DELETE FROM author_part")).rowcount
            print(f"  --force: удалил {n} строк author_part")
            # Сбрасываем последовательность: без этого перенарезка выдаст те же
            # части с другими id, и author_part, приехавшая на вторую машину,
            # разойдётся с той, что уже там лежит.
            conn.execute(text(
                "SELECT setval(pg_get_serial_sequence('author_part', 'id'), 1, false)"))

        n = conn.execute(text(SQL_INSERT)).rowcount
        print(f"  author_part: вставлено {n} строк")
        n = conn.execute(text(SQL_SET_PART_ID)).rowcount
        print(f"  post_tag: проставлен part_id у {n} строк")
        conn.execute(text("ANALYZE author_part"))

        report(conn, "author_part")
        ok = run_checks(conn, "author_part", "post_tag")
        if not ok:
            trans.rollback()
            print("\nПРОВАЛ ИНВАРИАНТОВ -> ROLLBACK. В базе ничего не изменилось.")
            sys.exit(1)

        trans.commit()
        committed = True
        print("\nCOMMIT. Нарезка записана.")
    finally:
        if not committed and trans.is_active:
            trans.rollback()
        conn.close()


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    main()
