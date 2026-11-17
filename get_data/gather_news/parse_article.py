import bisect
import datetime
import re
from urllib.parse import urljoin

from bs4 import BeautifulSoup

import constants

# "5 августа 2026" - there is no machine-readable date on the page at all.
RE_DATE = re.compile(r"(\d{1,2})\s+([^\W\d_]+)\s+(\d{4})", re.UNICODE)


def _clean(node) -> str:
    """Text of one block on one line: inline tags glued back, spaces collapsed.

    get_text(" ") and not get_text("\\n") inside a block on purpose: a line
    break between every text node would cut "Изменён <b>Тигр</b>: броня" into
    three lines and turn one edit into three. The newline lives between blocks,
    not inside one.

    split() also eats &nbsp; (\\xa0 counts as whitespace for it), which the site
    scatters through patch notes.
    """
    return " ".join(node.get_text(" ", strip=True).split())


def _collect_images(body, order: dict) -> list[dict]:
    images = []
    for img in body.select(constants.NEWS_SEL_IMG):
        src = (img.get("src") or "").strip()
        if not src:
            continue

        caption = None
        figure = img.find_parent("figure")
        if figure is not None:
            node = figure.select_one(constants.NEWS_SEL_CAPTION)
            if node is not None:
                caption = _clean(node) or None

        images.append({
            "url": urljoin(constants.NEWS_STATIC, src),
            "caption": caption,
            "_at": order[id(img)],
        })
    return images


def _body_text(body, order: dict) -> tuple[str, list[int]]:
    """Flat text of the article: one paragraph per line, no HTML.

    The separator is "\\n" and that is the whole point. In a patch note a
    paragraph is an <li>; get_text() without a separator glues the whole list of
    edits into one string, and after that nothing can cut it back into edits.

    Figures go out whole (picture + caption) before anything is read: a caption
    is not an edit, and in the corpus it is noise that matches ideas by words.

    Nested blocks are counted once: <li><p>text</p></li> is one paragraph, and
    selecting both would write it twice.

    The fallback is deliberately one line, not "\\n"-joined text nodes: it fires
    only when the body has no <p> and no <li> at all, i.e. it is bare text in a
    div, and splitting that by text nodes would break sentences on every <a>.
    """
    for junk in body.select(constants.NEWS_SEL_DROP):
        junk.decompose()

    blocks = body.select(constants.NEWS_SEL_BLOCKS)
    inner = {id(b) for b in blocks}
    lines, at = [], []
    for block in blocks:
        if any(id(parent) in inner for parent in block.parents):
            continue
        line = _clean(block)
        if line and line not in constants.NEWS_DROP_LINES:
            lines.append(line)
            at.append(order[id(block)])

    if not lines:
        return _clean(body), []
    return "\n".join(lines), at


def parse(html: str, news_id: int, lang="ru") -> dict:
    """One article page -> the row of `updates`.

    Raises ValueError on anything missing or unreadable. It is the driver that
    decides what to do with it, and it skips this one article and goes on: a
    single unreadable article must not end the whole run.

    Nothing is invented here. An article without a date is not written with a
    NULL date "for now" - the whole corpus answers "when", so a dateless row would
    be dead weight that still counts as done. It is skipped loudly instead, and
    the next run picks it up (the crawl is idempotent).

    An absent tag, on the other hand, is normal and is not an error: many news
    have no tag, and that is data about the site, not a parsing failure.
    """
    soup = BeautifulSoup(html, "html.parser")   # lxml is not in requirements

    title = soup.select_one(constants.NEWS_SEL_TITLE)
    if title is None:
        raise ValueError(f"gather_news {news_id}: no title ({constants.NEWS_SEL_TITLE})")
    title = _clean(title)
    if not title:
        raise ValueError(f"gather_news {news_id}: empty title")

    body = soup.select_one(constants.NEWS_SEL_BODY)
    if body is None:
        raise ValueError(f"gather_news {news_id}: no body ({constants.NEWS_SEL_BODY})")

    order = {id(tag): n for n, tag in enumerate(body.find_all(True))}
    images = _collect_images(body, order)

    text, at = _body_text(body, order)
    if not text:
        raise ValueError(f"gather_news {news_id}: empty body")

    for image in images:
        image["after"] = bisect.bisect_left(at, image.pop("_at"))

    date = soup.select_one(constants.NEWS_SEL_DATE)
    if date is None:
        raise ValueError(f"gather_news {news_id}: no date ({constants.NEWS_SEL_DATE})")
    published_at = _to_date(_clean(date), news_id, lang)

    tag = soup.select_one(constants.NEWS_SEL_TAG)
    tag = _clean(tag) if tag is not None else ""

    return {
        "news_id": news_id,
        "lang": lang,
        "title": title,
        "text": text,
        # "" never reaches the table: absence of a tag is written one way only,
        # and the CHECK on the column holds exactly that.
        "site_tag": tag or None,
        "images": images,
        "published_at": published_at,
    }


def _to_date(raw: str, news_id: int, lang="ru") -> datetime.date:
    """«5 августа 2026» -> date(2026, 8, 5).

    The month comes from a closed dictionary of twelve and not from locale
    parsing: the run must behave the same on Windows and on the VPS, and
    strptime with a Russian locale does not.
    """
    m = RE_DATE.search(raw)
    if m is None:
        raise ValueError(f"gather_news {news_id}: unreadable date {raw!r}")
    day, month, year = m.group(1), m.group(2).lower(), m.group(3)
    months = {"ru": constants.NEWS_MONTHS, "en": constants.NEWS_MONTHS_EN}[lang]
    if month not in months:
        raise ValueError(f"gather_news {news_id}: unknown month {month!r} in {raw!r}")
    return datetime.date(int(year), months[month], int(day))
