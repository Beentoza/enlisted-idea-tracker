"""Отдельный проход ТОЛЬКО за тоном: спасает ли это резкие теги.

ИДЕЯ (предложена Кириллом). Сейчас один запрос делает всё сразу: темы, сводку и
теги постов. Резкие теги при этом теряются — недобор 6 из 26 в соло и 11 из 26 в
батче. Похоже, темы забирают внимание: когда в итерации 1 число тем выросло,
недобор сразу поднялся с 6 до 8.

Здесь тон считается ОТДЕЛЬНЫМ запросом, без тем и сводки:
    промпт втрое короче (только правила тона + чеклист),
    схема — только post_id и tone,
    выход на пост ~12 токенов вместо ~25.

Меряем на голдсете (единственная ручная разметка, 103 поста, 26 резких), в обоих
режимах, и сравниваем с полным промптом:

               соло   батч
    боевой       6     11     <- недобор из 26
    new6         8     13

Если отдельный проход даёт заметно меньше — двухпроходная схема окупается, и
пункт 4 из критериев готовности закрывается не текстом промпта, а разделением.

    .venv\\Scripts\\python.exe -u -m experiments.tone_only_probe
"""
import csv
import json
import sys
import time
from collections import Counter, defaultdict
from pathlib import Path
from typing import Literal

import httpx
from google.genai import errors, types
from pydantic import BaseModel

from LLM_posts.LLM_requests import client, serialize

sys.stdout.reconfigure(encoding="utf-8")

HERE = Path(__file__).resolve().parent
MODEL = "models/gemini-3.1-flash-lite"
HARSH = {"challenge", "condescend", "dismiss"}
PAUSE = 13

Tone = Literal["neutral", "friendly", "deescalate", "challenge",
               "condescend", "dismiss", "mock_dev"]


class PostTone(BaseModel):
    post_id: int
    tone: Tone


class CellTones(BaseModel):
    cell_id: int
    posts: list[PostTone]


class ToneOut(BaseModel):
    cells: list[CellTones]


# Правила тона — слово в слово из боевого промпта, чтобы разница была ТОЛЬКО в
# том, что убраны темы и сводка. Иначе сравнение мерило бы две правки сразу.
TONE_PROMPT = """
You analyze posts from a Russian-language forum of the online game Enlisted
(WWII setting: infantry, tanks, aviation, squads, tech trees, battle rating).

## INPUT
One or more blocks. Each starts with `===== CELL <cell_id> =====` and holds all
posts of ONE person within ONE month, one per line, each starting with [post_id].
Posts come from different threads and are unrelated. You see only this person's
side of the conversation.

## TASK
For EVERY post, output exactly one entry: `post_id` and `tone`. Not one extra,
none skipped — even "+1", "согласен", "ок" get an entry. Every post_id in the
answer must exist in that same block. Copy `cell_id` verbatim.

## tone
Tone is defined by the ATTITUDE TOWARD THE INTERLOCUTOR, not by the topic and not
by the mood in general. Pick ONE, the most pronounced:

- neutral    — an ordinary on-topic reply: a fact, a question, an opinion, an
               argument on the merits without going after the person.
- friendly   — warmth directed at people: helps, explains, thanks, praises,
               supports.
- deescalate — DEFUSES a conflict: reconciles the arguing sides, concedes the
               opponent is right, apologizes, asks people to calm down, releases
               tension with a joke. Not to be confused with neutral: here a
               conflict exists and the person is putting it out.
- challenge  — going at the interlocutor: daring them to argue, needling,
               demanding proof, "ты вообще читал?", "давай, покажи свою статистику".
- condescend — talking down: "ты не понимаешь основ", "иди учи матчасть",
               lecturing as if to a child, condescending irony aimed at the person.
- dismiss    — throws away the interlocutor's argument without engaging: "чушь",
               "не смеши", "мимо", "это не аргумент", devalues the opponent's
               experience.
- mock_dev   — a REPROACH OR SARCASM ADDRESSED TO THE AUTHORS of the game: the
               developers, Gaijin, "разрабы", or an update treated as their
               doing: "разрабы опять сломали", "спасибо за очередной нерф",
               "когда уже пофиксите". Even a profane attack on the developers is
               mock_dev, not challenge.

               A demand to change the game is mock_dev ONLY when it carries
               reproach or irritation at the authors:
               - "верните заявки за задачи, не понимаю почему не понравилась
                 предыдущая система" — a constructive proposal -> neutral;
               - "а можно не коробки двигать, а убрать сраные серые зоны,
                 которые убивают тебя каждый раз?" — irritation plus a jab -> mock_dev.

               These are NOT mock_dev — tag them neutral: describing a bug while
               blaming no one ("в конюшне стреляешь в проём, а стены домов
               простреливаются"); asking for a feature calmly ("введите перк на
               доп. опыт"); griping about the game with nobody blamed ("гринд
               конский"); a joke about a game object ("10-сантиметровая опора
               зенитных пушек покинула чат").

Harshness toward the GAME and harshness toward a PERSON are different things.
Do not conflate them.

## THE CHECK — never tag by inertia
neutral is a verdict, not a safe fallback: it means you looked at how the
interlocutor is treated and found nothing aimed at them, warm or cold. Tagging a
whole month neutral is almost always a mistake — it means the posts were skimmed,
not read. Before you write neutral for a post, run it through BOTH halves.

Aimed at the interlocutor, cold:
1. Does the post demand evidence, or dare them to produce it — "покажи скриншот",
   "скинь цифры", "сколько раз ты так делал?", "откуда информация?" -> challenge.
2. Does it tell them they do not know, did not read, or did not think — "если ты
   не знал", "для невнимательных есть тема", "сначала подумай", "открою тайну"
   -> condescend.
3. Does it throw the argument away instead of answering it — "это тут при чём",
   "бесполезно", "не аргумент", "дальше я читать не стал" -> dismiss.

Aimed at the interlocutor, warm — these get missed exactly as often:
4. Does it thank, praise, support, wish well, or help willingly — "спасибо за
   фидбек", "удачной игры", "отличная идея, поддерживаю", "передал разработчикам"
   -> friendly.
5. Does it put out a conflict — concedes the opponent is right, apologizes, asks
   people to stop — "давайте не будем", "извини за наезд", "признаю, ты прав"
   -> deescalate.

Only when all five are "no" is the post neutral. A long, sharply written reply
that argues with the SUBSTANCE stays neutral — the tag is about how the
interlocutor is treated, not about temperature. But a post whose whole point is
a jab at, or a kindness to, the interlocutor is never neutral.
"""


def load_gold():
    cells, gold = defaultdict(list), {}
    with (HERE / "goldset_manual.tsv").open(encoding="utf-8-sig", newline="") as f:
        for row in csv.DictReader(f, delimiter="\t"):
            pid = int(row["post_id"])
            cells[row["ячейка"]].append((pid, row["текст"]))
            gold[pid] = [t.strip() for t in row["gold_тон"].split("|") if t.strip()]
    ordered = [{"cell_id": i, "key": k, "posts": [{"post_id": p, "text": t} for p, t in v]}
               for i, (k, v) in enumerate(cells.items(), 1)]
    return ordered, gold


def ask(cells):
    cfg = types.GenerateContentConfig(
        system_instruction=TONE_PROMPT, temperature=0,
        response_mime_type="application/json", response_schema=ToneOut,
        thinking_config=types.ThinkingConfig(thinking_budget=0))
    payload = [{"cell_id": c["cell_id"], "posts": c["posts"]} for c in cells]
    for _ in range(5):
        try:
            resp = client.models.generate_content(model=MODEL, contents=serialize(payload), config=cfg)
        except (httpx.HTTPError, errors.APIError) as error:
            print(f"    {type(error).__name__} -> sleep 30", flush=True)
            time.sleep(30)
            continue
        try:
            out, usage = {}, resp.usage_metadata
            for cell in json.loads(resp.text)["cells"]:
                for p in cell.get("posts", []):
                    out[int(p["post_id"])] = p["tone"]
            return out, usage
        except (json.JSONDecodeError, KeyError, TypeError, ValueError):
            time.sleep(10)
            continue
    return {}, None


def score(tags, gold):
    strict = lenient = miss = under = false_harsh = 0
    for pid, alts in gold.items():
        got = tags.get(pid)
        if got is None:
            miss += 1
            continue
        strict += got == alts[0]
        lenient += got in alts
        under += got == "neutral" and bool(HARSH & set(alts))
        false_harsh += got in HARSH and alts == ["neutral"]
    n = len(gold)
    return {"строго": round(strict * 100 / n, 1), "мягко": round(lenient * 100 / n, 1),
            "недобор": under, "ложных": false_harsh, "потеряно": miss,
            "neutral%": round(sum(1 for t in tags.values() if t == "neutral") * 100 / max(len(tags), 1), 1)}


def main():
    cells, gold = load_gold()
    n_harsh = sum(1 for a in gold.values() if HARSH & set(a))
    print(f"голдсет: {len(cells)} ячеек, {len(gold)} постов, резких {n_harsh}")
    print(f"промпт тона: {len(TONE_PROMPT)} знаков (полный боевой — 16426)\n")

    results = {}
    # соло
    tags, out_tok = {}, 0
    for i, c in enumerate(cells, 1):
        got, usage = ask([c])
        tags.update(got)
        if usage:
            out_tok += usage.candidates_token_count or 0
        if i < len(cells):
            time.sleep(PAUSE)
    results["соло"] = score(tags, gold)
    results["соло"]["выход"] = out_tok
    print(f"соло:  {results['соло']}")
    time.sleep(PAUSE)

    # батч
    got, usage = ask(cells)
    results["батч"] = score(got, gold)
    results["батч"]["выход"] = (usage.candidates_token_count if usage else 0)
    print(f"батч:  {results['батч']}")

    print("\n" + "=" * 72)
    print(f"{'прогон':<24}{'строго':>8}{'мягко':>8}{'недобор':>9}{'ложных':>8}{'neutral%':>10}")
    for label, r in results.items():
        print(f"{'только тон, ' + label:<24}{r['строго']:>8}{r['мягко']:>8}"
              f"{r['недобор']:>9}{r['ложных']:>8}{r['neutral%']:>10}")
    print(f"{'полный промпт, соло':<24}{91.3:>8}{96.1:>8}{6:>9}{0:>8}{74.8:>10}   <- боевой")
    print(f"{'полный промпт, батч':<24}{88.3:>8}{91.3:>8}{11:>9}{0:>8}{77.7:>10}   <- боевой")
    print(f"\nрезких в голдсете: {n_harsh}. Недобор — сколько из них ушло в neutral.")
    (HERE / "tone_only_probe.json").write_text(
        json.dumps(results, ensure_ascii=False, indent=2), encoding="utf-8")


if __name__ == "__main__":
    main()
