import time

import requests

import constants
from helpers.logger import internal_logger as logger

# One session for the whole run: keep-alive instead of a new TLS handshake per
# page. UA is the same string the forum crawler introduces itself with.
_session = requests.Session()
_session.headers["User-Agent"] = constants.NEWS_UA


def _request(url: str):
    for attempt in range(constants.NEWS_TRIES):
        try:
            r = _session.get(url, timeout=constants.NEWS_TIMEOUT)
        except requests.exceptions.RequestException as e:
            logger.warning(f"Attempt {attempt} network error on {url}: {e}")
            time.sleep(2 * (attempt + 1))
            continue

        if r.status_code == 404:
            return None

        if r.status_code == 429:
            timer = int(r.headers.get("Retry-After", 5) or 5)  # None → 5
            logger.warning(f"Attempt {attempt} rate-limited on {url}, timer {timer}")
            time.sleep(timer)
            continue

        r.raise_for_status()
        return r

    raise RuntimeError(f"fetch: {constants.NEWS_TRIES} attempts failed for {url}")


def get(path: str) -> str | None:
    """HTML of one page, or None if the site says there is no such page (404).

    404 IS AN ANSWER, NOT A FAILURE. It is how the list ends: /ru/gather_news/page/67/
    returns 404 and that is the stop sign of pagination. Retrying it would just
    knock on a wall three times, so it comes back as None and the caller decides
    what it means (end of list for pagination, a gone article for the driver).

    Everything else that failed after NEWS_TRIES attempts raises: a network
    error must not look like an empty page, otherwise a broken connection would
    silently end the crawl with "no more gather_news".

    Timeout is not cosmetics - the same lesson as main.get: without it a hung
    answer holds the process forever, and with a transaction open it holds locks
    in the database too.
    """
    r = _request(constants.NEWS_SITE + path)
    if r is None:
        return None
    # The site serves UTF-8, but requests guesses ISO-8859-1 when the header
    # has no charset - saying it out loud is cheaper than debugging mojibake.
    r.encoding = "utf-8"
    return r.text


def get_bytes(url: str) -> tuple[bytes, str] | None:
    """Bytes of one image and its mime, or None if the file is gone (404).

    Takes a FULL url, not a path: images live on the static host, not on
    NEWS_SITE. r.content, never r.text - decoding JPEG bytes as text destroys
    the file. Mime comes from the header, not from the extension: the CDN
    serves .jpg as image/webp often enough, and Gemini rejects a wrong mime
    with an error that looks like a refusal of the model.
    """
    r = _request(url)
    if r is None:
        return None
    return r.content, r.headers.get("Content-Type", "image/jpeg").split(";")[0]
