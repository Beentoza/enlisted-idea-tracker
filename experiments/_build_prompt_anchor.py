"""Собирает experiments/prompt_anchor.txt из боевого prompt.txt.

Не копия руками: читает боевой файл и применяет четыре замены. Всё, что не
попало под замену, остаётся ПОБАЙТОВО тем же — иначе A/B мерил бы разницу
между двумя разными текстами, а не эффект правки.

ЧТО МЕНЯЕТСЯ И ЗАЧЕМ
  1. порядок вывода themes -> summary  становится  summary -> themes.
     Сейчас темы пишутся первыми, до того как модель выложила хоть что-то
     конкретное; на этом шаге дешёвый ответ — родовой ярлык. Саммари при том
     же промпте выходит конкретным, значит специфика у модели есть — она просто
     появляется позже, чем нужна.
  2. у темы появляется поле anchor — точная цитата из постов. У родового имени
     цитаты не существует: "японское вооружение в игре" никто не писал. Это
     превращает "будь конкретным" в требование, которое нечем обойти.
  3. правило ANCHORED: хотя бы одно содержательное слово имени обязано
     буквально встречаться в постах. Проверяется механически, в отличие от
     прилагательного SPECIFIC, которое модель должна оценить сама.
  4. строка 67-68 боевого промпта требует называть тему "not as a quote from
     the post" — это прямая инструкция обобщать, и она противоречит пунктам
     2-3. Переписана: обобщать до предмета, но из слов автора.

Запуск:  python -m experiments._build_prompt_anchor
"""
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
# Источник — ЗАМОРОЖЕННАЯ копия боевого промпта до правки, а не сам prompt.txt:
# после внедрения 01.08 боевой файл и есть результат этой сборки, и читать его
# как источник значило бы применять замены поверх уже применённых.
SRC = HERE.parent / "LLM_posts" / "_archive" / "prompt_pre_anchor.txt"
DST = HERE / "prompt_anchor.txt"

# --- 1. заголовок раздела OUTPUT: порядок полей -----------------------------
OLD_ORDER = """## OUTPUT — three fields, produced in this order: themes -> summary -> posts
Order matters: you first name the themes, then write the summary, and only then
go post by post attaching a tone and a theme id to each one. Never renumber or
edit the themes once you have written them — the ids in `posts` must point at
the list you already produced."""

NEW_ORDER = """## OUTPUT — three fields, produced in this order: summary -> themes -> posts
Order matters: you FIRST write the summary, naming the concrete things this
person named — the weapon, the vehicle, the map, the mechanic, the number. Only
then do you name the themes, and you build them out of those same concrete
things: the summary is the material the themes are made of, not a retelling of
them. Last, go post by post attaching a tone and a theme id to each one. Never
renumber or edit the themes once you have written them — the ids in `posts`
must point at the list you already produced."""

# --- 2. объект темы: +anchor ------------------------------------------------
OLD_LIST = """A list of objects `{id, name}`, at most 8 items. HOW MANY depends on the size of
the month:"""
NEW_LIST = """A list of objects `{id, name, anchor}`, at most 8 items. HOW MANY depends on the
size of the month:"""

OLD_NAME = """- `name` — in Russian, a noun or noun phrase of 2-5 words, in the nominative
  case, lowercase: "нерф урона финки", "разброс при беге", "медали за бой".
Rules for `name`:"""
NEW_NAME = """- `name` — in Russian, a noun or noun phrase of 2-5 words, in the nominative
  case, lowercase: "нерф урона финки", "разброс при беге", "медали за бой".
- `anchor` — an EXACT quote from this person's posts, 3 to 10 words, copied
  character for character, that is the reason this theme exists. Not a
  paraphrase and not your own wording. Write the anchor BEFORE the name and
  build the name out of it. If you cannot find a run of words in the posts that
  the theme is made of, the theme does not exist — drop it. Filling anchor with
  invented text is the worst possible answer: it hides a fabricated theme.
Rules for `name`:
- ANCHORED, and this is checked mechanically, not by taste: at least one
  content word of `name` MUST occur literally in the posts. Take the name apart
  word by word and look each one up in the text. "японское вооружение в игре"
  fails — nobody wrote those words; "винтовка тип хей" passes — it is right
  there. A name that survives only because it describes the general area of the
  discussion is not a theme, it is a category."""

# --- 3. снятие противоречия: "not as a quote from the post" -----------------
OLD_OUTSIDE = """Themes are later compared across people, so name the subject the way an outside
observer would name it, not as a quote from the post."""
NEW_OUTSIDE = """Themes are later compared across people, so trim the anchor down to the SUBJECT
it is about — drop the verbs, the complaint and the sentence around it — but
trim it out of the person's own words, not into a general category. "разрабы
опять срезали урон финки" -> "урон финки", not "баланс оружия"."""

REPLACEMENTS = [
    ("порядок вывода", OLD_ORDER, NEW_ORDER),
    ("объект темы +anchor", OLD_LIST, NEW_LIST),
    ("правило ANCHORED", OLD_NAME, NEW_NAME),
    ("снятие противоречия", OLD_OUTSIDE, NEW_OUTSIDE),
]


def main():
    src = SRC.read_text(encoding="utf-8")
    out = src
    for label, old, new in REPLACEMENTS:
        if out.count(old) != 1:
            print(f"ОТКАЗ: фрагмент «{label}» найден {out.count(old)} раз, ожидался 1.\n"
                  f"       Боевой prompt.txt изменился — сверить и поправить скрипт.")
            sys.exit(2)
        out = out.replace(old, new)
        print(f"  [ok] {label}")

    # Раздел summary физически переезжает выше раздела themes: заголовок в
    # OUTPUT переставлен, а порядок в теле обязан ему соответствовать, иначе
    # модель читает инструкцию, противоречащую самой себе.
    i_th = out.index("### themes — what the person talked about")
    i_sum = out.index("### summary — the picture of the month")
    i_posts = out.index("### posts — one entry per input post_id")
    themes_block, summary_block = out[i_th:i_sum], out[i_sum:i_posts]
    out = out[:i_th] + summary_block + themes_block + out[i_posts:]
    print("  [ok] блоки summary и themes переставлены местами")

    DST.write_text(out, encoding="utf-8")
    print(f"\n{DST.name}: {len(out)} символов (боевой {len(src)}), "
          f"дельта {len(out) - len(src):+}")


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    main()
