import re
import time

import constants
from get_data.gather_news import fetch
from helpers.logger import internal_logger as logger

# /ru/news/show/<news_id>-<slug>-ru/ - the id is the only part we keep, the slug
# is not checked by the server and the url is rebuilt from the id when needed.
RE_ITEM = re.compile(r'href="/{lang}/news/show/(\d+)-[^"]*"')


def collect(start_page: int = 1, max_pages: int = None,
            known: set[int] = frozenset(), lang="ru") -> list[int]:
    """news_id of every article the ru list shows, newest first.

    Only the list, never a range of ids. Some ids are missing from the ru list,
    so walking the range would mean pointless 404s on someone else's site and,
    worse, would make "the article is gone" and "the article was never in ru"
    the same event.

    The ?tags= filter is not used either: it drops the news that carry no tag at
    all, and many older patch notes are exactly there.

    Two stop signs, and both are needed:
      - 404 - the honest end of pagination;
      - a page that brought nothing new - insurance against a site that starts
        serving the last page forever instead of 404.
    """
    max_pages = max_pages or constants.NEWS_MAX_PAGES
    seen: dict[int, None] = {}
    page = start_page

    while page < start_page + max_pages:
        path = (constants.NEWS_LIST_PATH.format(lang=lang) if page == 1
                else constants.NEWS_PAGE_PATH.format(page=page, lang=lang))
        html = fetch.get(path)
        if html is None:
            logger.info(f"list: page {page} is 404, that is the end")
            break

        found = [int(x) for x in dict.fromkeys(re.findall(RE_ITEM.pattern.replace("{lang}", re.escape(lang)), html))]
        new = [i for i in found if i not in seen]
        if not new:
            logger.warning(f"list: page {page} brought nothing new, stopping")
            break

        seen.update({i: None for i in new})
        logger.info(f"list: page {page}, +{len(new)}, total {len(seen)}")
        if known and all(i in known for i in new):
            logger.info(f"list: page {page} is all stored already, stopping")
            break
        page += 1
        time.sleep(constants.NEWS_PAUSE_SEC)

    return list(seen)
