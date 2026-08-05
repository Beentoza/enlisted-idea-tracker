"""Прогон ОДНОГО автора — глазная проверка Summary / тем / тегов.

Отличие от main.py и main_gemma.py: те тянут ячейки из ОБЩЕГО пула (какие
попадутся), этот берёт только ячейки заданного автора и гонит их все подряд.
Пул не задевается: выбираются строки строго по author_id, застолбление то же
самое (`update_cell` проставляет model), так что параллельный боевой прогон
эти ячейки не заберёт.

Батчи набираются жадно под бюджет модели (вход/выход из constants.py), порядок —
по месяцам. Ячейка, которая одна не влезает в бюджет выхода, уходит запросом в
одиночку (с предупреждением) — иначе она не обработается никогда.

Запуск из корня проекта:
    python -m LLM_posts._archive.main_one_author --user _TheLucky                 # flash-lite
    python -m LLM_posts._archive.main_one_author --user _TheLucky --model gemma   # как в бою для мелких ячеек
    python -m LLM_posts._archive.main_one_author --user _TheLucky --dry           # только план батчей, без LLM
    python -m LLM_posts._archive.main_one_author --user _TheLucky --reset         # сбросить прошлый прогон автора и гнать заново

Артефакты (папка experiments/):
    report_<ник>.md   — саммари, темы, раскладка тегов по месяцам;
    tags_<ник>.tsv    — post_id / месяц / тег / текст поста, для глазной проверки тегов.
"""
import argparse
import sys
import time
from collections import Counter
from datetime import datetime
from pathlib import Path

from sqlalchemy import select, update

import constants
from LLM_posts import collect_posts, LLM_requests
from database.db_functions import db_authormonth, db_post_tag
from database.models.AuthorMonth import AuthorMonth
from database.models.PostTag import PostTag
from database.models.Users import User
from database.uow import UnitOfWork
from helpers.logger import internal_logger as logger

sys.stdout.reconfigure(encoding="utf-8")

# ключ -> (модель, бюджет входа, бюджет выхода)
MODELS = {
    "flash": ("models/gemini-3.1-flash-lite", constants.GEMINI_TOKENS_INPUT, constants.GEMINI_TOKENS_OUTPUT),
    "gemma": ("models/gemma-4-31b-it", constants.GEMMA_TOKENS_INPUT, constants.GEMMA_TOKENS_OUTPUT),
}

OUT_DIR = Path(__file__).resolve().parents[1] / "experiments"


def resolve_author(session, user: str | None, author_id: int | None):
    """Ник -> (users.id, ник). author_id имеет приоритет, если задан явно."""
    if author_id is not None:
        row = session.execute(select(User.id, User.username).where(User.id == author_id)).first()
    else:
        row = session.execute(select(User.id, User.username).where(User.username == user)).first()
    if row is None:
        raise SystemExit(f"Автор не найден: {user or author_id}")
    return row[0], row[1]


def reset_author(session, author_id: int) -> tuple[int, int]:
    """Откат прошлого прогона ЭТОГО автора: ячейки в исходное, теги постов в NULL."""
    cells = session.execute(
        update(AuthorMonth)
        .where(AuthorMonth.author_id == author_id)
        .values(model=None, status=None, summary=None, themes=None, retries=0)
    ).rowcount
    tags = session.execute(
        update(PostTag).where(PostTag.author_id == author_id).values(tag=None)
    ).rowcount
    return cells, tags


def free_cells(session, author_id: int):
    """Свободные ячейки автора в хронологическом порядке (форма строки — как у
    селекторов пула: id, author_id, year_month, tokens_input, tokens_output)."""
    return session.execute(
        select(AuthorMonth.id, AuthorMonth.author_id, AuthorMonth.year_month,
               AuthorMonth.tokens_input, AuthorMonth.tokens_output)
        .where(AuthorMonth.author_id == author_id,
               AuthorMonth.model.is_(None),
               AuthorMonth.status.is_(None),
               AuthorMonth.retries == 0)
        .order_by(AuthorMonth.year_month)
    ).all()


def month_cells(session, author_id: int, month: str):
    """Один конкретный месяц, независимо от его состояния: чистим результат прошлого
    прохода по этой ячейке и отдаём её на прогон. Нужно, чтобы отделить промпт от
    батча — та же ячейка соло против неё же в батче."""
    ym = datetime.strptime(month, "%Y-%m").date()
    rows = session.execute(
        select(AuthorMonth.id, AuthorMonth.author_id, AuthorMonth.year_month,
               AuthorMonth.tokens_input, AuthorMonth.tokens_output)
        .where(AuthorMonth.author_id == author_id, AuthorMonth.year_month == ym)
    ).all()
    for row in rows:
        session.execute(
            update(AuthorMonth).where(AuthorMonth.id == row.id)
            .values(model=None, status=None, summary=None, themes=None, retries=0))
        session.execute(
            update(PostTag).where(PostTag.author_id == author_id,
                                  PostTag.created_at >= row.year_month,
                                  PostTag.created_at < collect_posts.get_data(row.year_month))
            .values(tag=None))
    return rows


def failed_cells(session, author_id: int):
    """Ячейки, забракованные прошлым проходом (status=false). Их добираем ПООДИНОЧКЕ:
    в батче модель делит внимание и роняет посты, соло-запросом обычно проходит."""
    rows = session.execute(
        select(AuthorMonth.id, AuthorMonth.author_id, AuthorMonth.year_month,
               AuthorMonth.tokens_input, AuthorMonth.tokens_output)
        .where(AuthorMonth.author_id == author_id,
               AuthorMonth.status.is_(False))
        .order_by(AuthorMonth.year_month)
    ).all()
    # снимаем застолбление прошлого прохода, иначе update_cell перезапишет, а
    # status=false останется висеть до успешной записи
    for row in rows:
        db_authormonth.release_cell(session, row.id)
    return rows


def pack(rows, in_budget: int, out_budget: int):
    """Жадная нарезка ячеек на батчи под бюджет модели."""
    batches, cur, cur_in, cur_out = [], [], 0, 0
    for row in rows:
        if row.tokens_input > in_budget or row.tokens_output > out_budget:
            if cur:
                batches.append(cur)
                cur, cur_in, cur_out = [], 0, 0
            logger.warning(f"cell {row.id} ({row.year_month}) одна не влезает в бюджет "
                           f"({row.tokens_input} in / {row.tokens_output} out) — гоню в одиночку")
            batches.append([row])
            continue
        if cur and (cur_in + row.tokens_input > in_budget or cur_out + row.tokens_output > out_budget):
            batches.append(cur)
            cur, cur_in, cur_out = [], 0, 0
        cur.append(row)
        cur_in += row.tokens_input
        cur_out += row.tokens_output
    if cur:
        batches.append(cur)
    return batches


def run_batch(batch, model: str, tag: str) -> tuple[int, int, int]:
    """Один запрос к модели: застолбить -> собрать посты -> LLM -> разложить по БД."""
    with UnitOfWork() as uow:
        for row in batch:
            db_authormonth.update_cell(uow.session, row.id, tag)

    cells = collect_posts.batch_posts_by_author_months(batch)
    n_posts = sum(len(c["posts"]) for c in cells)
    est_in = sum(r.tokens_input for r in batch)
    est_out = sum(r.tokens_output for r in batch)
    logger.info(f"[BATCH] cells={len(batch)} posts={n_posts} est_in={est_in} est_out={est_out}")

    t0 = time.time()
    try:
        response = LLM_requests.compress(LLM_requests.serialize(cells), llm_model=model)
    except Exception as error:                      # не роняем весь прогон из-за одного батча
        logger.exception(f"батч упал: {error}")
        with UnitOfWork() as uow:
            for cell in cells:
                db_authormonth.cell_failed_status(uow.session, cell["cell_id"])
        return 0, len(cells), 0

    parsed = LLM_requests.format_answer(response)
    if not parsed:
        logger.warning("ответ не распарсился — весь батч в failed")
        with UnitOfWork() as uow:
            for cell in cells:
                db_authormonth.cell_failed_status(uow.session, cell["cell_id"])
        return 0, len(cells), 0

    ok, bad, partial = LLM_requests.partition_cells(cells, parsed)
    logger.info(f"[BATCH] ok={len(ok)} partial={len(partial)} bad={len(bad)} dt={time.time() - t0:.1f}s")

    with UnitOfWork() as uow:
        for got in ok:
            db_authormonth.cell_success_status(uow.session, got["cell_id"], got.get("summary"), got.get("themes"))
            for post in got["posts"]:
                db_post_tag.update_post_tag(uow.session, post["post_id"], post["tone"],
                                            post.get("theme"), post.get("fit"))
        for got in partial:                         # дроп >=6%: теги пишем, сводку нет
            for post in got["posts"]:
                db_post_tag.update_post_tag(uow.session, post["post_id"], post["tone"],
                                            post.get("theme"), post.get("fit"))
            db_authormonth.cell_failed_status(uow.session, got["cell_id"])
        for cell in bad:
            db_authormonth.cell_failed_status(uow.session, cell["cell_id"])
    return len(ok), len(bad), len(partial)


def build_report(session, author_id: int, username: str, model: str):
    """Читаем из БД то, что реально записалось, и складываем два артефакта."""
    cells = session.execute(
        select(AuthorMonth.year_month, AuthorMonth.post_count, AuthorMonth.status,
               AuthorMonth.summary, AuthorMonth.themes, AuthorMonth.model, AuthorMonth.retries)
        .where(AuthorMonth.author_id == author_id)
        .order_by(AuthorMonth.year_month)
    ).all()
    posts = session.execute(
        select(PostTag.forum_post_id, PostTag.created_at, PostTag.tag, PostTag.text_clean,
               PostTag.theme, PostTag.fit)
        .where(PostTag.author_id == author_id)
        .order_by(PostTag.created_at)
    ).all()

    # месяц -> {id темы: имя}; нужно, чтобы в отчёте вместо голого номера стояло имя
    themes_by_month = {
        c.year_month.strftime("%Y-%m"): {t["id"]: t["name"] for t in (c.themes or [])}
        for c in cells
    }

    posts_by_month: dict[str, list] = {}
    for p in posts:
        posts_by_month.setdefault(p.created_at.strftime("%Y-%m"), []).append(p)

    by_month = {m: Counter(p.tag or "—" for p in ps) for m, ps in posts_by_month.items()}
    total_tags = Counter(p.tag or "—" for p in posts)

    done = sum(1 for c in cells if c.status is True)
    failed = sum(1 for c in cells if c.status is False)

    md = [f"# Прогон {username} (author_id={author_id})", "",
          f"- модель: `{model}`",
          f"- дата: {datetime.now():%Y-%m-%d %H:%M}",
          f"- ячеек: {len(cells)} (готово {done}, провалено {failed}, не тронуто {len(cells) - done - failed})",
          f"- постов: {len(posts)}, из них с тегом: {sum(v for k, v in total_tags.items() if k != '—')}",
          "",
          "## Теги по всему автору", "",
          "| тег | постов | доля |", "|---|---:|---:|"]
    for tag, n in total_tags.most_common():
        md.append(f"| {tag} | {n} | {n / max(len(posts), 1) * 100:.1f}% |")
    md += ["", "## По месяцам", ""]

    for c in cells:
        month = c.year_month.strftime("%Y-%m")
        state = {True: "ok", False: "failed", None: "—"}[c.status]
        md.append(f"### {month} — {c.post_count} постов ({state})")
        md.append("")
        # темы с раскладкой привязки: сколько постов село на тему ядром, сколько по касательной
        names = themes_by_month.get(month, {})
        month_posts = posts_by_month.get(month, [])
        core = Counter(p.theme for p in month_posts if p.theme and p.fit == "core")
        related = Counter(p.theme for p in month_posts if p.theme and p.fit == "related")
        if names:
            md.append("**Темы:**")
            md.append("")
            for tid, name in sorted(names.items()):
                md.append(f"- {tid}. {name} — core {core.get(tid, 0)}, related {related.get(tid, 0)}")
            md.append("")
            zero = sum(1 for p in month_posts if not p.theme)
            md.append(f"**Без темы:** {zero} из {len(month_posts)}")
        else:
            md.append("**Темы:** —")
        md.append("")
        md.append(f"**Саммари:** {c.summary or '—'}")
        md.append("")
        counts = by_month.get(month, Counter())
        md.append("**Теги:** " + (", ".join(f"{t}={n}" for t, n in counts.most_common()) or "—"))
        md.append("")

    OUT_DIR.mkdir(exist_ok=True)
    report_path = OUT_DIR / f"report_{username}.md"
    report_path.write_text("\n".join(md), encoding="utf-8")

    tsv_path = OUT_DIR / f"tags_{username}.tsv"
    with tsv_path.open("w", encoding="utf-8", newline="") as f:
        # theme_name рядом с id — иначе привязку глазами не проверить
        f.write("post_id\tmonth\ttag\ttheme\tfit\ttheme_name\ttext\n")
        for p in posts:
            month = p.created_at.strftime("%Y-%m")
            flat = " ".join((p.text_clean or "").split())
            name = themes_by_month.get(month, {}).get(p.theme, "") if p.theme else ""
            f.write(f"{p.forum_post_id}\t{month}\t{p.tag or ''}\t"
                    f"{'' if p.theme is None else p.theme}\t{p.fit or ''}\t{name}\t{flat}\n")

    return report_path, tsv_path, total_tags, done, failed, len(cells)


def main():
    ap = argparse.ArgumentParser(description="Прогон одного автора для глазной проверки")
    ap.add_argument("--user", help="ник на форуме, напр. _TheLucky")
    ap.add_argument("--author-id", type=int, help="users.id (приоритетнее ника)")
    ap.add_argument("--model", choices=sorted(MODELS), default="flash",
                    help="flash = gemini-3.1-flash-lite (быстро), gemma = как в бою для мелких ячеек")
    ap.add_argument("--max-cells", type=int, help="взять только первые N месяцев (дешёвый предпросмотр)")
    ap.add_argument("--month", help="прогнать ровно один месяц (YYYY-MM) соло, перетерев его прошлый результат")
    ap.add_argument("--solo", action="store_true",
                    help="одна ячейка = один запрос (замер голдсета: батч теряет резкие теги)")
    ap.add_argument("--retry", action="store_true",
                    help="добрать ячейки, забракованные прошлым проходом (status=false), по одной в запрос")
    ap.add_argument("--reset", action="store_true", help="сбросить прошлый прогон этого автора и гнать заново")
    ap.add_argument("--dry", action="store_true", help="показать план батчей и выйти, без запросов к LLM")
    ap.add_argument("--report-only", action="store_true", help="ничего не гонять, только пересобрать отчёт из БД")
    args = ap.parse_args()

    if not args.user and args.author_id is None:
        raise SystemExit("нужен --user или --author-id")

    model, in_budget, out_budget = MODELS[args.model]
    tag = f"one_author_{args.model}"

    with UnitOfWork() as uow:
        author_id, username = resolve_author(uow.session, args.user, args.author_id)
        if args.reset:
            cells_reset, tags_reset = reset_author(uow.session, author_id)
            print(f"[reset] ячеек сброшено: {cells_reset}, тегов снято: {tags_reset}")
        if args.month:
            rows = month_cells(uow.session, author_id, args.month)
            mode = f"ячеек за {args.month}"
        elif args.retry:
            rows = failed_cells(uow.session, author_id)
            mode = "забракованных ячеек"
        else:
            rows = free_cells(uow.session, author_id)
            mode = "свободных ячеек"

    print(f"[author] {username} (id={author_id}), {mode}: {len(rows)}")

    if args.report_only:
        rows = []
    elif not rows:
        print("[author] свободных ячеек нет — либо уже прогнано (нужен --reset), либо ячейки заняты")
    else:
        if args.max_cells:
            rows = rows[:args.max_cells]
        batches = ([[row] for row in rows] if (args.retry or args.month or args.solo)
                   else pack(rows, in_budget, out_budget))
        print(f"[plan] модель {model}, бюджет {in_budget} in / {out_budget} out -> батчей: {len(batches)}")
        for i, batch in enumerate(batches, 1):
            print(f"  batch {i}: ячеек {len(batch)}, "
                  f"{sum(r.tokens_input for r in batch)} in / {sum(r.tokens_output for r in batch)} out, "
                  f"месяцы {batch[0].year_month:%Y-%m}..{batch[-1].year_month:%Y-%m}")
        if args.dry:
            return

        total_ok = total_bad = total_partial = 0
        for i, batch in enumerate(batches, 1):
            print(f"[run] батч {i}/{len(batches)}...")
            ok, bad, partial = run_batch(batch, model, tag)
            total_ok += ok
            total_bad += bad
            total_partial += partial
            print(f"[run] батч {i}/{len(batches)}: ok={ok} partial={partial} bad={bad}")
            if len(batches) > 15 and i < len(batches):
                time.sleep(4)   # соло-прогон длинный: держим RPM (flash-lite = 15/мин)
        print(f"[run] итого ячеек: ok={total_ok} partial={total_partial} bad={total_bad}")

    with UnitOfWork() as uow:
        report_path, tsv_path, tags, done, failed, n_cells = build_report(uow.session, author_id, username, model)

    print(f"[report] ячеек готово {done}/{n_cells} (провалено {failed})")
    print("[report] теги: " + ", ".join(f"{t}={n}" for t, n in tags.most_common()))
    print(f"[report] {report_path}")
    print(f"[report] {tsv_path}")


if __name__ == "__main__":
    main()
