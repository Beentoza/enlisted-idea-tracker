import requests
import time
from helpers.logger import internal_logger as logger

minimal_timesleep = 0.02




BASE = "https://forum-ru.enlisted.net"
FORUM_BASES = {
    "ru": BASE,
    "en": "https://forum.enlisted.net",
}
S = requests.Session()
S.headers["User-Agent"] = "forum_statistic_gathering"



def get(path, forum="ru"):
    base = FORUM_BASES[forum]
    for attempt in range(10):
        try:
            r = S.get(f"{base}{path}", timeout=(10, 30))
        except requests.exceptions.RequestException as e:
            logger.warning(f"Attempt {attempt} network error on {path}: {e}")
            time.sleep(5)
            continue

        if r.status_code == 429:
            timer = int(r.headers.get("Retry-After", 5) or 5)  # an empty header also falls back to 5
            logger.warning(f"Attempt {attempt} rate-limited on {path}, timer {timer}")
            time.sleep(timer)
            continue

        r.raise_for_status()
        return r.json()

    raise RuntimeError(f"get: 10 attempts failed for {path}")
