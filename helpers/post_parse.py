"""Разбор пейлоада поста: производные поля, которых в JSON нет.

clean_cooked  — из cooked (HTML) достаёт чистый текст и список процитированных.
extract_like_count — вытаскивает лайки из actions_summary (элемент id==2).
"""
import html
import re

from bs4 import BeautifulSoup, NavigableString

LIKE_ACTION_ID = 2  # в Discourse actions_summary лайк — это action с id == 2

_SKIP_IMG_CLASS = re.compile(r"emoji|avatar|site-icon")
_IMG_HOSTS = ("i-enlisted.cdn.gaijin.net", "/uploads/")


def clean_cooked(cooked):
    """cooked (HTML) → (text_clean, quoted_users).

    text_clean: сначала ВЫРЕЗАЕМ все <aside class="quote"> (чужие цитаты — это не
    текст автора), потом get_text(). quoted_users: ники из data-username тех же
    aside (кого автор процитировал). Порядок важен: ники собираем ДО удаления.

    cooked пустой/None → (None, None).
    """
    if not cooked:
        return None, None

    soup = BeautifulSoup(cooked, "html.parser")
    quotes = soup.find_all("aside", class_="quote")

    quoted = []
    for q in quotes:
        name = q.get("data-username")
        if name and name not in quoted:
            quoted.append(name)

    for q in quotes:
        q.decompose()  # убрать цитату из дерева перед get_text

    text = soup.get_text(separator=" ", strip=True)
    return (text or None), (quoted or None)


def _image_url(img):
    if _SKIP_IMG_CLASS.search(" ".join(img.get("class") or [])):
        return None
    url = html.unescape(img.get("src") or "")
    return url if any(host in url for host in _IMG_HOSTS) else None


def marked_cooked(cooked):
    if not cooked:
        return None, []

    soup = BeautifulSoup(cooked, "html.parser")
    for q in soup.find_all("aside", class_="quote"):
        q.decompose()

    urls = []
    for img in soup.find_all("img"):
        url = _image_url(img)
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
    """actions_summary (список {id, count, ...}) → число лайков.

    Лайки — элемент с id == 2. Нет такого элемента (или всё None) → 0.
    """
    if not actions_summary:
        return 0
    for action in actions_summary:
        if action.get("id") == LIKE_ACTION_ID:
            return action.get("count", 0) or 0
    return 0
