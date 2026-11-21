"""Classifies every enlisted.net news item into updates.our_tag: what kind of news it is.

    python -m architect.gather_news.tag_backfill --dry-run   # show, do not write
    python -m architect.gather_news.tag_backfill             # write

The labels answer the Architect pipeline's question, not the site's
    The pipeline needs "what will be or was in the game". So a label answers one
    question: does the news contain a game change, and of what kind. The site's
    own tags are not suitable for that and are not used as a basis:
      - they do not separate "an event with a unique weapon" from "a sale": both
        are spread across «Акция», «Событие» and «Магазин»;
      - they were set by hand and are sometimes wrong (news_id 209 is a
        patchnote tagged «Объявление»), and some news have no tag at all;
      - most importantly, they answer "which section of the site does this go
        to", while we need "can a game change be extracted from it".

    The labels are deliberately spelled differently from the site's («Патчнот», not
    «Обновление»; «Девблог», not «В разработке») so that both a reader and SQL
    can tell whose label it is.

This file does not decide what goes into the patchnote corpus
    It only sorts news into sections: each section gets its own prompt, so the
    sections must be distinguishable. Selection and the date cutoff are done
    outside, in the query.

    The 2020 cutoff is not baked into the labels. News before 2020 are not needed
    because the forum opened only then and there is nothing to match a change
    against. But that is a property of the date, not of the kind of news:
    published_at is a separate column, and the rule stays visible in the query.

It writes nothing to site_tag
    Since the labels are not based on the site, site_tag must stay a mirror of
    the site: news without a site tag keep having none. Selection should be
    built on our_tag.

Two ways of assigning a label, and they are not equal
    Explicit lists (WITH_EDITS, NO_EDITS) — ids; every news item in them was read in full.
    FORMS — a regex on the title, for news whose title and body have the same
    shape from issue to issue: «Обновление X.Y.Z» with a changelog, «Дайджест
    модов», «Twitch Drops», «Тестирование обновления», battle pass seasons,
    screenshot contests, pre-orders, sales, «Боевые заметки». The forms were
    checked against the bodies, not just the titles.

    An explicit list always wins over a form. Otherwise «Боевой пропуск продлевается!»
    (737, 886) would land in the seasons section, although an extension is two
    lines with no content.

    Classify by the whole text, not by the title and the first paragraph. In
    news 354 the line about completing event tasks for rewards comes only after
    a few hundred characters, and the text before it reads like a memorial. The
    title alone is misleading too: «День высадки в Нормандии» was an event (354),
    a sale (556) and a devblog (763) in different years.
"""
import asyncio
import constants
import argparse
import re
import sys

from sqlalchemy import select, update

from database.models.Updates import Update
from database.factory import create_session_factory
from database.uow import UnitOfWork
from helpers.logger import internal_logger as logger

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

# --- news with a game change ------------------------------------------------

WITH_EDITS = {
    # Released changes as a list: «Обновление X.Y.Z», server updates,
    # ДЭЛ issues, large named updates («Пылающее небо», «Ржев»).
    "Патчнот": [77, 90, 99, 119, 134, 137, 138, 156, 160, 200, 206, 212, 237, 250,
                254, 258, 267, 271, 272, 289, 293, 307, 350, 379, 385, 415, 459,
                465, 472, 529, 532, 580, 611, 660, 673, 717, 771, 798, 829, 866,
                908, 912, 944, 948, 968, 979, 1001, 1012, 1045, 1081],
    # Time-limited activity with tasks and rewards: unique weapons, a new
    # format, modes brought back on request. The most valuable section after
    # patchnotes: it holds what the research trees do not have at all.
    "Событие": [68, 71, 76, 118, 126, 144, 166, 168, 226, 238, 244, 249, 253,
                270, 276, 286, 298, 309, 313, 322, 323, 326, 332, 348, 354, 363,
                366, 374, 377, 389, 400, 420, 433, 442, 446, 452, 462, 477, 482,
                484, 497, 505, 514, 517, 527, 528, 541, 549, 553, 558, 572, 581,
                589, 595, 612, 620, 631, 633, 641, 645, 652, 676, 678, 692, 694,
                696, 718, 724, 728, 730, 731, 732, 738, 746, 748, 753, 757, 763,
                768, 772, 774, 777, 785, 791, 794, 801, 809, 812, 830, 833, 839,
                846, 855, 867, 868, 878, 880, 892, 894, 897, 898, 900, 911, 915,
                919, 923, 928, 929, 934, 946, 954, 958, 962, 966, 977, 980, 984,
                987, 989, 991, 992, 995, 1005, 1013, 1026, 1027, 1028, 1030,
                1040, 1046, 1049, 1054, 1056, 1057, 1060, 1064, 1075, 1076,
                1087, 1090, 1091, 1092, 1097, 1100, 1140],
    # Seasons: season rewards are unique weapons available nowhere else.
    # Season extensions are not included, they go to «Анонс».
    "Боевой пропуск": [92, 95, 158, 265, 306, 362, 423, 473, 530, 587, 910],
    # Invitation to the test server: lists what is being tested, i.e. the same
    # upcoming major update. Duplicated by the patchnote just like a devblog,
    # but kept as a separate section because its format differs (what to test,
    # how to join).
    "Тест обновления": [639, 648, 658, 670, 713, 766],
    # A story about part of an upcoming (or just released) major update.
    # Changes from here are usually duplicated by that update's patchnote; the
    # section exists so that the duplication can be cut off with one condition.
    "Девблог": [15, 17, 22, 29, 31, 32, 39, 40, 41, 45, 46, 47, 49, 50, 51, 52,
                53, 74, 84, 94, 96, 98, 103, 110, 121, 129, 132, 133, 149, 150,
                155, 157, 159, 171, 185, 189, 190, 193, 194, 195, 196, 197, 203,
                208, 210, 218, 219, 235, 245, 251, 257, 259, 260, 261, 262, 263,
                264, 266, 281, 292, 295, 297, 300, 302, 303, 304, 305, 308, 329,
                334, 337, 338, 341, 342, 343, 345, 349, 351, 390, 398, 403, 405,
                407, 410, 411, 412, 413, 414, 425, 429, 432, 444, 448, 451, 453,
                455, 456, 458, 474, 486, 493, 496, 498, 509, 516, 518, 520, 522,
                523, 526, 538, 540, 547, 552, 571, 585, 594, 596, 599, 600, 604,
                606, 608, 609, 610, 630, 637, 642, 643, 651, 653, 655, 656, 663,
                664, 667, 669, 672, 675, 695, 698, 700, 706, 708, 709, 711, 712,
                715, 716, 723, 739, 743, 744, 749, 755, 759, 760, 762, 764, 767,
                770, 773, 779, 796, 797, 800, 807, 808, 819, 820, 821, 822, 823,
                824, 838, 850, 851, 853, 859, 861, 862, 864, 865, 883, 884, 896,
                901, 903, 905, 906, 920, 932, 935, 936, 937, 939, 942, 955, 965,
                969, 970, 971, 972, 1003, 1004, 1006, 1007, 1034, 1035, 1037,
                1039, 1044, 1065, 1067, 1071, 1072, 1073, 1078],
}

# --- no game change ---------------------------------------------------------

NO_EDITS = {
    # Project status: platforms, test phases and their results, services,
    # outages, battle pass extensions, alpha team recruitment. They do not
    # change the game.
    "Анонс": [3, 5, 6, 7, 9, 10, 11, 24, 25, 33, 36, 37, 38, 43, 44, 56, 58, 73,
              93, 97, 113, 116, 221, 222, 243, 357, 419, 468, 481, 567,
              598, 615, 627, 682, 685, 687, 701, 719, 726, 737, 783, 795, 841,
              845, 882, 886, 890, 963, 975, 978, 1010, 1098],
    "Дайджест модов": [359, 368, 372, 376, 380, 384, 397, 402, 471, 478, 501,
                       510, 542, 550, 557, 617, 626, 635, 644, 659, 683, 721],
    "Twitch Drops": [70, 82, 101, 109, 115, 125, 163, 215, 275, 314, 416],
    # Year and past-event summaries: a retelling of what already happened.
    "Итоги": [20, 69, 173, 255, 395, 470, 681, 735, 873, 1018, 1019],
    # Ban lists and anti-cheat changes.
    "Античит": [811, 816, 826, 847, 874, 891, 926, 961, 1000, 1011, 1055, 1095],
    "Ответы разработчиков": [18, 48, 140, 151, 356, 435, 574, 780, 781],
    # A question to players with an open outcome: it may never be implemented
    # (544 is such a case).
    "Опрос": [204, 285, 544, 922],
    "Магазин": [88, 241, 437, 438, 492, 495, 521, 525, 534, 556, 560, 583, 691,
                705, 710, 733, 831, 836, 858, 893, 907, 945, 952, 1022, 1080,
                1084],
    # Two lines with no content: an announcement of an announcement.
    "Тизер": [490, 515],
    # Memorial texts without tasks or rewards. Not to be confused with events
    # and sales of the same name: «День высадки в Нормандии» has been both.
    "Памятная дата": [28, 35],
    "Конкурс": [127],
    "Другие игры студии": [13, 23],
    "Гайд": [164],
    "Интервью": [30],
}

# --- stable forms -----------------------------------------------------------
# Title and body keep the same shape from issue to issue; checked against the bodies.
# Order matters: the first match wins.
FORMS = {
    "Патчнот": r"бновлени\w*\s+\d+\.\d+\.\d+|[Сс]ерверное обновление|елаем Enlisted",
    "Дайджест модов": r"[Дд]айджест модов",
    "Twitch Drops": r"Twitch Drops|Twitch-[Dd]rops",
    "Тест обновления": r"[Тт]естирование обновления",
    "Боевой пропуск": r"[Бб]оевой пропуск",
    "Конкурс": r"[Кк]онкурс",
    # Pre-order squads are new content that enters the game with a major update,
    # hence a section separate from «Магазин», which is just discounts on existing items.
    "Предзаказ": r"[Пп]редзаказ",
    "Магазин": r"аспродаж|кидк|[Вв]ременно в продаже",
    "Гайд": r"[Бб]оевые заметки",
}

# Reviewed and deliberately left without a label.
LEFT_BLANK = {
    311: "April Fools' joke about NFT; no edits can be extracted from it",
    34: "«Новые скриншоты» (new screenshots) - one sentence, announces and describes nothing",
}


def build_explicit() -> dict[int, str]:
    """One id, one label. Overlapping lists are caught here, not in the database."""
    plan: dict[int, str] = {}
    for vocab in (WITH_EDITS, NO_EDITS):
        for tag, ids in vocab.items():
            for news_id in ids:
                if news_id in plan:
                    raise ValueError(
                        f"gather_news {news_id}: two labels at once - {plan[news_id]!r} and {tag!r}")
                plan[news_id] = tag
    for news_id in LEFT_BLANK:
        if news_id in plan:
            raise ValueError(f"gather_news {news_id}: both labeled and in LEFT_BLANK")
    return plan


def build_plan(rows, lang="ru") -> tuple[dict[int, str], dict[int, str]]:
    """(labels, how each was assigned) for all news in the table."""
    explicit = build_explicit() if lang == "ru" else {}
    language_forms = FORMS if lang == "ru" else {
        constants.PATCH_TAG: r"(?i)^(?:(?:major |server )?update\b|making enlisted a better place\b)",
    }
    forms = {tag: re.compile(rx) for tag, rx in language_forms.items()}

    plan, how = {}, {}
    for news_id, title in rows:
        if news_id in explicit:
            plan[news_id], how[news_id] = explicit[news_id], "список"
        elif lang == "ru" and news_id in LEFT_BLANK:
            how[news_id] = "пусто"
        else:
            for tag, rx in forms.items():
                if rx.search(title):
                    plan[news_id], how[news_id] = tag, "форма"
                    break
    return plan, how


async def backfill(dry_run: bool = False, *, session_local, lang="ru") -> None:
    async with UnitOfWork(session_local) as uow:
        rows = (await uow.session.execute(
            select(Update.news_id, Update.title).where(Update.lang == lang))).all()

    plan, how = build_plan(rows, lang=lang)

    # A news item that matched neither a list nor a form is a gap in the
    # classification: it would silently drop out of any selection by our_tag.
    missed = sorted({r.news_id for r in rows} - set(how))
    if missed:
        titles = {r.news_id: r.title for r in rows}
        for news_id in missed:
            logger.warning(f"not classified: [{news_id}] {titles[news_id][:70]}")

    logger.info(f"classified: {len(plan)} of {len(rows)}, "
                f"{len(LEFT_BLANK)} left blank")
    counts = {}
    for news_id, tag in plan.items():
        counts.setdefault(tag, [0, 0])[0 if how[news_id] == "список" else 1] += 1
    for tag, (by_list, by_form) in sorted(counts.items(), key=lambda x: -sum(x[1])):
        group = "has edits" if tag in WITH_EDITS or tag in ("Предзаказ", "Тест обновления") else "no edits"
        logger.info(f"  {tag:<24} {by_list + by_form:>4}  (by list {by_list}, "
                    f"by form {by_form}; {group})")

    if dry_run:
        logger.info("dry run - nothing written")
        return

    # One transaction for the whole classification: it is applied fully or not
    # at all. Unlike the crawl, which talks to a remote site and must save its
    # progress in pieces, here all data is already at hand, and half a
    # classification is worse than none.
    async with UnitOfWork(session_local) as uow:
        # Only our_tag is written. site_tag is a mirror of the site and is
        # fixed by a re-crawl, not here.
        for news_id, _ in rows:
            if lang == "en" and news_id not in plan:
                continue
            statement = update(Update).where(Update.news_id == news_id, Update.lang == lang)
            if lang == "en":
                statement = statement.where(Update.our_tag.is_(None))
            await uow.session.execute(statement.values(our_tag=plan.get(news_id)))


async def main() -> None:
    engine, session_local = create_session_factory(
        constants.SYNC_POOL_SIZE, constants.SYNC_MAX_OVERFLOW, constants.SYNC_POOL_TIMEOUT,
    )
    try:
        ap = argparse.ArgumentParser(description="classify news into updates.our_tag")
        ap.add_argument("--lang", choices=("ru", "en"), default="ru")
        ap.add_argument("--dry-run", action="store_true",
                        help="show the classification and write nothing")
        args = ap.parse_args()
        await backfill(dry_run=args.dry_run, session_local=session_local, lang=args.lang)
    finally:
        await engine.dispose()


if __name__ == "__main__":
    asyncio.run(main())
