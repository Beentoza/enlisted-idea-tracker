"""Ручное добавление юзера по ССЫЛКЕ на его пост (для удалённых аккаунтов).

Когда Gaijin-аккаунт удалён, /u/{username}.json даёт 404 и активность не
перечислить. Но уцелевшие посты на форуме всё ещё несут в пейлоаде user_id и
username. Даём ссылку на любой его пост — скрипт достаёт оттуда автора и пишет
его в users. Форумный user_id — это ключ, по которому ВСЕ его посты
(posts.author_user_id) сразу сшиваются с этой записью.

Запуск:
    python -m forum.add_user_manual "https://forum-ru.enlisted.net/t/slug/149923/45"
    python -m forum.add_user_manual "<url>" --dry            # только показать, не писать
"""
import re
import sys
from forum.api import get
from database.uow import UnitOfWork
from database.db_functions.db_user import add_user


def parse_url(url):
    """Из /t/{slug}/{topic_id}/{post_number} достаём topic_id и post_number."""
    m = re.search(r"/t/(?:[^/]+/)?(\d+)(?:/(\d+))?", url)
    if not m:
        raise SystemExit(f"Не разобрал ссылку: {url}\nНужен вид .../t/slug/ТЕМА/НОМЕР")
    topic_id = int(m.group(1))
    post_number = int(m.group(2)) if m.group(2) else 1
    return topic_id, post_number


def fetch_post(topic_id, post_number):
    page = (post_number - 1) // 20 + 1
    data = get(f"/t/{topic_id}.json?page={page}")
    for p in data["post_stream"].get("posts", []):
        if p.get("post_number") == post_number:
            return p
    # не нашли точный номер — вернём первый пост страницы как запасной вариант
    posts = data["post_stream"].get("posts", [])
    return posts[0] if posts else None


def main():
    args = sys.argv[1:]
    if not args:
        raise SystemExit('Дай ссылку на пост: python -m forum.add_user_manual "<url>"')

    url = args[0]
    dry = "--dry" in args

    topic_id, post_number = parse_url(url)
    print(f"=== topic {topic_id}, post_number {post_number} ===", flush=True)

    p = fetch_post(topic_id, post_number)
    if not p:
        raise SystemExit("Пост не найден по ссылке.")

    custom = p.get("user_custom_fields") or {}
    pixel = custom.get("PixelStorm_id")

    print("--- АВТОР ПОСТА ---", flush=True)
    print(f"  user_id            = {p.get('user_id')}   <-- КЛЮЧ, по нему сошьются посты", flush=True)
    print(f"  username           = {p.get('username')}", flush=True)
    print(f"  name               = {p.get('name')}", flush=True)
    print(f"  PixelStorm_id      = {pixel}", flush=True)
    print(f"  primary_group_name = {p.get('primary_group_name')}", flush=True)

    if p.get("user_id") is None:
        raise SystemExit("У поста нет user_id (автор полностью обезличен) — сшивать не по чему.")

    if dry:
        print("--dry: ничего не записал.", flush=True)
        return

    with UnitOfWork() as uow:
        add_user(
            uow.session,
            user_id=p.get("user_id"),
            username=p.get("username"),
            avatar_template=p.get("avatar_template"),
            primary_group_name=p.get("primary_group_name"),
            pixelstorm_id=str(pixel) if pixel is not None else None,
        )
    print(f"=== Записан user_id={p.get('user_id')} ({p.get('username')}). "
          f"Посты сшиваются по author_user_id. ===", flush=True)


if __name__ == "__main__":
    main()
