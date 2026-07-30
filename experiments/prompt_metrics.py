"""Механические метрики ответа модели: темы, привязка постов, summary.

Зачем отдельный модуль: goldset_prompt_ab.py меряет ТОЛЬКО тон (есть ручная
разметка). Проблемы 1, 3, 4, 5 из разбора — имена тем, граница core/related,
число тем, запреты в summary — не мерились НИКОГДА. Ручной разметки на них нет
и не будет (имя темы не с чем сравнивать побуквенно), поэтому меряем то, что
проверяется механически и совпадает с формулировкой самого требования.

Все метрики детерминированы: один и тот же JSON даёт одни и те же числа.
"""
import re
import unicodedata

# ---------------------------------------------------------------- имена тем

# Слова-пустышки. Сравнение по префиксу-основе, чтобы падеж не мешал: "механи"
# ловит механика/механики/механиках.
#
# СПИСОК ШИРЕ, ЧЕМ prompt.txt:40-42, И ЭТО РЕШЕНИЕ, А НЕ ДОЛГ. Промпт называет
# девять слов (баланс, механики, оружие, игра, обновление, ошибки, баги,
# проблемы, улучшение), здесь их 37. Проверка фазы 0 (2026-07-30): урезание до
# девяти делает линейку слепой ко ВСЕМ ТРЁМ именам, которые промпт сам называет
# плохими прямым текстом (prompt.txt:44-46) — "баланс классов и техники",
# "проблемы с серверами", "предложения по улучшению". Значит отстал промпт, а не
# линейка, и резать нечего.
#
# Критерий, по которому список пополняется (Кирилл, 2026-07-30, из prompt.txt:67
# "Themes are later compared across people"): тема существует, чтобы отличать
# ЭТОГО человека от остальных. Общее слово допустимо, только если уточнение
# называет предмет, который человек ВЫБРАЛ САМ. "баланс пулемётов" — выбрал из
# сотни видов оружия; "баланс вооружения", "баланс классов и техники" — это
# разделы игры целиком, они есть у всех. Отсюда основы техник, вооруж, систем,
# контент, прогресси, геймплей: это названия КАТЕГОРИЙ, не выбранных объектов.
#
# Чего список сделать не может, и это не лечится дописыванием основ: "проблемы с
# серверами" — предмет конкретный, но общий на весь форум, различать людей он не
# может. Такое имя ловится не лексиконом, а частотой имени по авторам корпуса;
# метрики на это в проекте нет. Отдельная незакрытая линейка, не долг этого файла.
#
# Что править в промпте (фаза 1, не раньше боевого прогона): формулировку
# prompt.txt:50. Она не противоречит примерам 44-46 — она недоописана, не сказано,
# что считается уточнением. Список запретов и примеры трогать не надо: примеры
# взяты из реальных ответов и служат эталоном.
GENERIC_STEMS = (
    "баланс", "механи", "оруж", "вооруж", "техник", "обновлен", "ошибк", "баг",
    # "класс" — категория того же сорта, что техника и вооружение: классы есть у
    # всех игроков, никто их не выбирал. Без этой основы "баланс классов и
    # техники" выпадает из пустых, как только правило половин приходит к «пусты
    # обе», — а промпт зовёт это имя плохим прямым текстом (prompt.txt:44).
    "класс",
    "проблем", "улучшен", "интерфейс", "эргономик", "экономик", "валют",
    "прогресси", "контент", "систем", "геймплей", "аспект", "элемент",
    "особенност", "изменен", "предложен", "нововведен", "функционал",
    "возможност", "недостатк", "качеств", "критик", "обсужден", "дискусс",
    "впечатлен", "мнени", "различн", "разн", "общ", "прочее", "другое",
)
# "игра/игровой" — пустышка, но "игрок" осмысленно; ловим точным списком форм
GENERIC_EXACT = {
    "игра", "игры", "игре", "игру", "игрой", "игровой", "игровые", "игровых",
    "игрового", "игровым", "тема", "темы", "вопрос", "вопросы", "вопросов",
}
STOPWORDS = {
    "и", "в", "во", "на", "с", "со", "для", "по", "при", "за", "о", "об", "от",
    "к", "у", "из", "без", "про", "не", "или", "а", "но", "же", "как",
}

WORD_RE = re.compile(r"[а-яёa-z0-9\-]+", re.IGNORECASE)


def _norm(text: str) -> str:
    return unicodedata.normalize("NFKC", (text or "")).replace("ё", "е").lower()


def content_words(name: str) -> list[str]:
    """Слова имени без предлогов/союзов."""
    return [w for w in WORD_RE.findall(_norm(name)) if w not in STOPWORDS and len(w) > 1]


def is_generic_word(word: str) -> bool:
    if word in {_norm(w) for w in GENERIC_EXACT}:
        return True
    return any(word.startswith(_norm(stem)) for stem in GENERIC_STEMS)


def is_enumeration_half(half: str) -> bool:
    """Часть имени, отрезанная по "и", — элемент ПЕРЕЧИСЛЕНИЯ, а не половина склейки.

    Два признака, оба проверяемые, без эвристики на глаз:
      - в части есть цифра — "баланс 2 и 3 бр" перечисляет боевые рейтинги;
      - в части меньше двух содержательных слов — одиночное существительное это
        член списка ("интерфейс и навигация"), а не половина склеенного имени.
    Такая часть в правило половин не входит: считать её пустой половиной нельзя.
    """
    words = content_words(half)
    if len(words) < 2:
        return True
    return any(ch.isdigit() for ch in _norm(half))


def glued_halves(name: str) -> list[str]:
    """Половины склейки через "и" — без элементов перечисления. Пусто, если "и" нет."""
    halves = re.split(r"\s+и\s+", _norm(name))
    if len(halves) < 2:
        return []
    return [h for h in halves if not is_enumeration_half(h)]


def is_generic_name(name: str) -> bool:
    """Имя пустое, если в нём НЕТ ни одного конкретного слова, либо если оно
    склеено через "и" и пусты ВСЕ половины склейки.

    Второе — дословно prompt.txt:52-54: "If a name contains 'и' and BOTH halves
    are generic, the theme is wrong". Прежняя редакция валила имя, когда пуста
    ХОТЯ БЫ ОДНА половина, — правило строже промпта, оно одно наказало 22 имени
    из 29 на всех артефактах. Оно же съедало "баланс 2 и 3 бр": сплит давал
    ["баланс 2", "3 бр"], фильтр len(w) > 1 терял цифру, первая половина
    оказывалась пустой. Теперь такие части отсекает is_enumeration_half.

    Оговорка на будущее. Без защиты от перечисления ветка склейки была бы мёртвым
    кодом: "и" лежит в STOPWORDS, content_words режет половины тем же фильтром,
    что целое имя, поэтому «все половины пустые» ⟺ «все слова пустые» — проверка
    строкой выше. Живой её делает именно отсев перечислений: слово из выброшенной
    части в счёт не идёт, и склейка вида "баланс механик и бр" валится, хотя "бр"
    конкретен. На артефактах 07-28 (287 имён) эта ветка не поймала ничего сверх
    первой проверки — если она начнёт ловить, смотреть глазами, а не верить.
    """
    words = content_words(name)
    if not words:
        return True
    if all(is_generic_word(w) for w in words):
        return True
    glued = glued_halves(name)
    return bool(glued) and all(
        all(is_generic_word(w) for w in content_words(half)) for half in glued)


def anchored(name: str, post_text: str) -> bool:
    """Есть ли в постах ячейки хоть одно КОНКРЕТНОЕ слово из имени темы.

    Проверка по основе (первые 5 символов) — падежи и число не должны мешать.
    Метрика для требования «имя строится из объекта, названного в постах»:
    неякорное имя модель придумала, а не вычитала.
    """
    body = _norm(post_text)
    for w in content_words(name):
        if is_generic_word(w):
            continue
        stem = w[:5] if len(w) > 5 else w
        if stem in body:
            return True
    return False


# ---------------------------------------------------------------- summary

SUMMARY_CHECKS = {
    # начинать со слов «Игрок»/«Пользователь» промпт запрещает прямым текстом
    "начало_игрок": lambda s: bool(re.match(r"^\W*(игрок|пользователь|автор)\b", _norm(s))),
    "слово_активно": lambda s: bool(re.search(r"\bактивн\w*", _norm(s))),
    # глаголы без объекта — та же жалоба, только другими словами
    "пустой_глагол": lambda s: bool(re.search(
        r"\b(обсуждает|участвует|делится|высказывает|выражает|затрагивает)\b\s+"
        r"(игровые\s+механик\w+|различные\s+\w+|разные\s+\w+|темы|вопросы|мнени\w+|дискусси\w+)",
        _norm(s))),
    "оценка_тона": lambda s: bool(re.search(
        r"\b(резк\w+|вежлив\w+|скептичн\w+|токсичн\w+|конструктивн\w+|агрессивн\w+|"
        r"саркастичн\w+|критичн\w+)\b", _norm(s))),
}


def summary_flags(summary: str) -> list[str]:
    return [name for name, test in SUMMARY_CHECKS.items() if test(summary or "")]


# ---------------------------------------------------------------- по ячейке

def theme_band(n_posts: int) -> tuple[int, int]:
    """Сколько тем ТРЕБУЕТСЯ при таком числе постов.

    Границы — требование задачи, одинаковое для всех версий промпта, чтобы
    версии сравнивались по одной линейке (в самих промптах формулировки разные).
    """
    if n_posts >= 30:
        return 4, 8
    if n_posts >= 10:
        return 3, 5
    return 0, 8


def score_cell(cell: dict, posts_sent: list[dict]) -> dict:
    """Метрики одной вернувшейся ячейки."""
    themes = cell.get("themes") or []
    names = [t.get("name", "") for t in themes]
    body = " ".join((p.get("text") or "") for p in posts_sent)
    n_posts = len(posts_sent)
    lo, hi = theme_band(n_posts)

    got = cell.get("posts") or []
    core = sum(1 for p in got if p.get("fit") == "core")
    related = sum(1 for p in got if p.get("fit") == "related")
    zero = sum(1 for p in got if not p.get("theme"))
    attached = core + related

    return {
        "n_posts": n_posts,
        "n_returned": len(got),
        "n_themes": len(themes),
        "band": (lo, hi),
        "band_ok": lo <= len(themes) <= hi,
        "names": names,
        "n_generic": sum(1 for n in names if is_generic_name(n)),
        "n_unanchored": sum(1 for n in names if not anchored(n, body)),
        "core": core,
        "related": related,
        "zero": zero,
        "zero_rate": zero / len(got) if got else 0.0,
        "related_rate": related / attached if attached else 0.0,
        "summary": cell.get("summary", ""),
        "summary_flags": summary_flags(cell.get("summary", "")),
        "tones": [p.get("tone") for p in got],
        "all_neutral": bool(got) and all(p.get("tone") == "neutral" for p in got),
        "neutral_rate": sum(1 for p in got if p.get("tone") == "neutral") / len(got) if got else 0.0,
    }


def aggregate(cell_scores: list[dict]) -> dict:
    """Свод по всем ячейкам прогона."""
    if not cell_scores:
        return {}
    n_names = sum(len(c["names"]) for c in cell_scores)
    n_posts = sum(c["n_returned"] for c in cell_scores)
    attached = sum(c["core"] + c["related"] for c in cell_scores)
    zero_rates = [c["zero_rate"] for c in cell_scores]
    big = [c for c in cell_scores if c["n_posts"] >= 30]

    def pct(part, whole):
        return round(part * 100 / whole, 1) if whole else 0.0

    return {
        "cells": len(cell_scores),
        "posts": n_posts,
        "themes_total": n_names,
        "generic_pct": pct(sum(c["n_generic"] for c in cell_scores), n_names),
        "unanchored_pct": pct(sum(c["n_unanchored"] for c in cell_scores), n_names),
        "band_ok_pct": pct(sum(1 for c in cell_scores if c["band_ok"]), len(cell_scores)),
        "themes_median": sorted(c["n_themes"] for c in cell_scores)[len(cell_scores) // 2],
        "themes_big_median": (sorted(c["n_themes"] for c in big)[len(big) // 2] if big else None),
        "related_pct": pct(sum(c["related"] for c in cell_scores), attached),
        "zero_pct": pct(sum(c["zero"] for c in cell_scores), n_posts),
        "zero_spread": (round(min(zero_rates) * 100, 1), round(max(zero_rates) * 100, 1)),
        "all_neutral_cells": sum(1 for c in cell_scores if c["all_neutral"]),
        "neutral_pct": pct(sum(1 for c in cell_scores for t in c["tones"] if t == "neutral"), n_posts),
        "summary_bad": sum(1 for c in cell_scores if c["summary_flags"]),
    }
