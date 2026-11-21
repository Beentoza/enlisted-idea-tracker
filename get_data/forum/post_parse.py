"""Post payload parsing: derived fields that are not in the JSON.

clean_cooked  — extracts plain text from cooked (HTML).
extract_like_count — extracts likes from actions_summary (the element with id==2).
"""
import html
import re
from urllib.parse import urljoin, urlsplit

from bs4 import BeautifulSoup, NavigableString

LIKE_ACTION_ID = 2  # in Discourse actions_summary a like is the action with id == 2

_SKIP_IMG_CLASS = re.compile(r"emoji|avatar|site-icon")
_IMG_HOSTS = ("i-enlisted.cdn.gaijin.net", "/uploads/")


def clean_cooked(cooked):
    """cooked (HTML) → text_clean.

    First removes every <aside class="quote"> (quotes of other users are not the
    author's text), then calls get_text().

    Empty/None cooked → None.
    """
    if not cooked:
        return None

    soup = BeautifulSoup(cooked, "html.parser")
    for q in soup.find_all("aside", class_="quote"):
        q.decompose()

    text = soup.get_text(separator=" ", strip=True)
    return text or None


def _image_url(img, *, forum="ru"):
    if _SKIP_IMG_CLASS.search(" ".join(img.get("class") or [])):
        return None
    if forum == "en":
        link = img.find_parent("a", class_="lightbox")
        original = link.get("href") if link else None
        url = html.unescape(original or img.get("data-orig-src") or img.get("src") or "")
        url = urljoin("https://forum.enlisted.net", url)
        parsed = urlsplit(url)
        if parsed.scheme not in ("http", "https") or not (
                parsed.hostname == "i-enlisted.cdn.gaijin.net" or
                (parsed.hostname == "forum.enlisted.net" and parsed.path.startswith("/uploads/"))):
            return None
        return url
    url = html.unescape(img.get("src") or "")
    return url if any(host in url for host in _IMG_HOSTS) else None


def marked_cooked(cooked, *, forum="ru"):
    if not cooked:
        return None, []

    soup = BeautifulSoup(cooked, "html.parser")
    for q in soup.find_all("aside", class_="quote"):
        q.decompose()

    if forum == "en":
        for quote in soup.find_all("blockquote"):
            quote.decompose()

    urls = []
    for img in soup.find_all("img"):
        url = _image_url(img, forum=forum)
        if not url:
            continue
        urls.append(url)
        box = img.find_parent("div", class_="lightbox-wrapper")
        name = box.find(class_="filename") if box else None
        name = name.get_text(strip=True) if name else ""
        (box or img).replace_with(NavigableString(f" [img{len(urls)}] {name} "))

    text = soup.get_text(separator=" ", strip=True)
    return (text or None), urls


def extract_like_count(actions_summary):
    """actions_summary (list of {id, count, ...}) → like count.

    Likes are the element with id == 2. No such element (or all None) → 0.
    """
    if not actions_summary:
        return 0
    for action in actions_summary:
        if action.get("id") == LIKE_ACTION_ID:
            return action.get("count", 0) or 0
    return 0
