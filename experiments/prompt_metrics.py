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

# Слова-пустышки. Список ровно тот, что промпт объявляет запрещённым как ЯДРО
# темы, плюс те, что вылезли в жалобах на последний прогон (интерфейс,
# эргономика, экономика, валюта, прогрессия). Сравнение по префиксу-основе,
# чтобы падеж не мешал: "механик" ловит механика/механики/механиках.
GENERIC_STEMS = (
    "баланс", "механи", "оруж", "вооруж", "техник", "обновлен", "ошибк", "баг",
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


def is_generic_name(name: str) -> bool:
    """Имя пустое, если в нём НЕТ ни одного конкретного слова, либо если оно
    склеено через "и" и хотя бы одна половина целиком пустая.

    Вторая половина правила — из самого промпта ("gluing two vague halves with
    'и' is NOT a way to be specific") и из жалобы: «прогрессия и боевой пропуск»
    считается плохим именем, хотя "боевой пропуск" конкретен.
    """
    words = content_words(name)
    if not words:
        return True
    if all(is_generic_word(w) for w in words):
        return True
    # склейка через "и": каждая половина должна нести своё конкретное слово
    halves = re.split(r"\s+и\s+", _norm(name))
    if len(halves) > 1:
        for half in halves:
            hw = content_words(half)
            if hw and all(is_generic_word(w) for w in hw):
                return True
    return False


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
