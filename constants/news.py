"""News from enlisted.net, the second source of patchnotes for the architect pipeline.

Crawl settings: where to go and how often.
"""

# --- crawl -----------------------------------------------------------------

NEWS_SITE = "https://enlisted.net"
# The first list page has no /page/1/, later ones are /page/N/. A 404 on the
# page after the last one marks the end of the list.
NEWS_LIST_PATH = "/{lang}/news/"
NEWS_PAGE_PATH = "/{lang}/news/page/{page}/"
# The article URL is built from news_id: the server does not check the slug,
# only the -ru suffix is required (/show/1099/ → 404, /show/1099-x-ru/ → 200).
# That is why the URL is not stored in the table.
NEWS_ARTICLE_PATH = "/{lang}/news/show/{news_id}-x-{lang}/"

# The tag filter /ru/news/?tags=<tag> is not used: it skips untagged news, and
# some old patchnotes are untagged. The crawl walks the full list instead.

# Politeness toward someone else's site, not an optimization.
NEWS_PAUSE_SEC = 0.7
NEWS_TIMEOUT = (10, 30)       # (connect, read), same as get() in forum/api.py
NEWS_TRIES = 3
# Guard against an endless loop if the site stops returning 404 past the last page.
NEWS_MAX_PAGES = 200
NEWS_UA = "forum_statistic_gathering"
NEWS_STATIC = "https://static.enlisted.net"

# Article selectors. The tag may be missing.
NEWS_SEL_TITLE = "h1.en-article__title"
NEWS_SEL_TAG = "div.en-article__info > a.en-news-tag"
NEWS_SEL_DATE = "time.en-article__date"
NEWS_SEL_BODY = "div.en-news-item__content"
# Body paragraphs. Patchnotes use <li>, older news use <p>; section headings
# inside the body appear as <h2>/<h3>.
NEWS_SEL_BLOCKS = "p, li, h1, h2, h3, h4, blockquote"
# Removed together with their content: the image and its caption.
NEWS_SEL_DROP = "figure, figcaption, script, style, noscript"
NEWS_SEL_IMG = "img"
NEWS_SEL_CAPTION = "figcaption"
# Site boilerplate. It normally sits outside the body (the en-share block comes
# after the article), so the list is short and only covers the case when an
# editor typed the same words into the text.
NEWS_DROP_LINES = ("Обсудить на форуме", "Поделитесь с друзьями:")

# The page has no machine-readable date, only a Russian text date like "5 August 2026".
NEWS_MONTHS = {
    "января": 1, "февраля": 2, "марта": 3, "апреля": 4,
    "мая": 5, "июня": 6, "июля": 7, "августа": 8,
    "сентября": 9, "октября": 10, "ноября": 11, "декабря": 12,
}

NEWS_MONTHS_EN = {
    "january": 1, "february": 2, "march": 3, "april": 4,
    "may": 5, "june": 6, "july": 7, "august": 8,
    "september": 9, "october": 10, "november": 11, "december": 12,
}
