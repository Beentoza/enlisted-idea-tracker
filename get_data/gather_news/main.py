"""Crawl of enlisted.net/ru/news into the `updates` table.

    python -m architect.gather_news.main --dry-run --limit 5   # look, write nothing
    python -m architect.gather_news.main                       # only unseen news
    python -m architect.gather_news.main --all                 # full re-crawl
"""
import asyncio
import argparse
import datetime
import sys
import time
from zoneinfo import ZoneInfo

import constants
from get_data.gather_news import list_news, parse_article, tag_backfill, fetch
from database.db_functions import db_update
from database.factory import create_session_factory
from database.uow import UnitOfWork
from helpers.logger import internal_logger as logger

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")


async def store(item: dict, *, session_local) -> None:
    """One news item = one transaction = one commit."""
    async with UnitOfWork(session_local) as uow:
        await db_update.add_update(uow.session, **item)
    logger.debug(f"gather_news {item['news_id']} stored")


async def stored_ids(*, session_local, lang="ru") -> set[int]:
    """news_id already in the table."""
    async with UnitOfWork(session_local) as uow:
        return await db_update.get_stored_news_ids(uow.session, lang=lang)


async def crawl(limit: int = 0, start_page: int = 1, pages: int = 0,
          everything: bool = False, dry_run: bool = False, *, session_local, lang="ru") -> None:
    known = set() if everything else await stored_ids(session_local=session_local, lang=lang)
    ids = list_news.collect(start_page, pages or None, known, lang=lang)
    listed = len(ids)
    ids = [i for i in ids if i not in known]
    logger.info(f"{listed - len(ids)} of {listed} already stored")

    if limit:
        ids = ids[:limit]

    logger.info(f"gather_news to walk: {len(ids)}")
    done = gone = failed = no_tag = 0

    for n, news_id in enumerate(ids, 1):
        try:
            html = fetch.get(constants.NEWS_ARTICLE_PATH.format(news_id=news_id, lang=lang))
            if html is None:
                # the list gave the link, the article answers 404 - it was
                # taken down between the two requests
                gone += 1
                logger.warning(f"[{n}/{len(ids)}] gather_news {news_id} is 404")
                continue

            item = parse_article.parse(html, news_id, lang=lang)
            item['published_at'] = datetime.datetime.combine(item['published_at'], datetime.time(17), ZoneInfo("Europe/Moscow"))
            if item["site_tag"] is None:
                no_tag += 1

            if dry_run:
                logger.info(f"{item['published_at']} | {item['site_tag'] or '-':<22} | "
                            f"{item['title'][:60]}")
                logger.info(f"  {len(item['text'])} chars, "
                            f"{item['text'].count(chr(10)) + 1} paragraphs, "
                            f"{len(item['images'])} images")
            else:
                await store(item, session_local=session_local)
            done += 1

        except Exception as e:
            failed += 1
            logger.error(f"[{n}/{len(ids)}] gather_news {news_id} failed: {type(e).__name__}: {e}")
        finally:
            time.sleep(constants.NEWS_PAUSE_SEC)

    logger.info(f"listed {listed} | walked {len(ids)} | "
                f"{'parsed' if dry_run else 'stored'} {done} | "
                f"gone {gone} | failed {failed} | without a tag {no_tag}")
    if failed:
        logger.warning("failed ones are not lost: the run is idempotent, "
                       "start it again and they will be retried")

    await tag_backfill.backfill(dry_run=dry_run, session_local=session_local, lang=lang)


async def main() -> None:
    engine, session_local = create_session_factory(
        constants.SYNC_POOL_SIZE, constants.SYNC_MAX_OVERFLOW, constants.SYNC_POOL_TIMEOUT,
    )
    try:
        ap = argparse.ArgumentParser(description="crawl enlisted.net news into updates")
        ap.add_argument("--lang", choices=("ru", "en"), default="ru")
        ap.add_argument("--limit", type=int, default=0,
                        help="walk only the first N news (recon)")
        ap.add_argument("--start-page", type=int, default=1,
                        help="start pagination from this page")
        ap.add_argument("--pages", type=int, default=0,
                        help="read only N list pages (recon; default - to the 404)")
        ap.add_argument("--all", dest="everything", action="store_true",
                        help="walk stored news again too (refreshes site_tag)")
        ap.add_argument("--dry-run", action="store_true",
                        help="parse and print, write nothing")
        args = ap.parse_args()

        await crawl(limit=args.limit, start_page=args.start_page, pages=args.pages,
              everything=args.everything, dry_run=args.dry_run, session_local=session_local, lang=args.lang)
    finally:
        await engine.dispose()


if __name__ == "__main__":
    asyncio.run(main())
