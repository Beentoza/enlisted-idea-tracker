# the id alone is enough: the forum redirects /t/{id} to the full topic url,
# and the news site accepts an empty slug after "{id}-"
FORUM_TOPIC_URL = "https://forum-ru.enlisted.net/t/{}"
NEWS_URL = "https://enlisted.net/ru/news/show/{}-/"

FORUM_TOPIC_URLS = {"ru": FORUM_TOPIC_URL, "en": "https://forum.enlisted.net/t/{}"}
NEWS_URLS = {
    "ru": "https://enlisted.net/ru/news/show/{}-x-ru/",
    "en": "https://enlisted.net/en/news/show/{}-x-en/",
}
