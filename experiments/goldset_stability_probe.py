"""Устойчивость тон-разметки: три повтора × три режима на одном голдсете.

Отвечает на два вопроса разом:
  1. РАЗБРОС. temp=0, но одна и та же ячейка в разных прогонах даёт разные теги.
     Насколько? Если размах между повторами перекрывает разницу между промптами,
     сравнивать промпты по одному прогону нельзя.
  2. ОБЪЁМ. На голдсете (8 ячеек / 103 поста) батч не хуже соло, а на боевой
     ячейке августа-2021 внутри батча на 515 постов резкость исчезала. Значит
     подозрение не на батч как таковой, а на его РАЗМЕР. Режим `bigbatch` кладёт
     те же 8 ячеек голдсета внутрь крупного батча (добивка случайными ячейками
     до ~500 постов) и считает метрики ТОЛЬКО по голдсетовым постам.

Промпт берётся текущий (prompt.py, v3). В БД ничего не пишется.

Запуск из корня проекта:  python -m experiments.goldset_stability_probe
"""
import statistics
import sys
import time

from sqlalchemy import func, select

from LLM_posts.collect_posts import batch_posts_by_author_months
from database.models.AuthorMonth import AuthorMonth
from database.uow import UnitOfWork
from experiments.goldset_prompt_ab import PROMPTS, ask, load_gold, load_prompt

sys.stdout.reconfigure(encoding="utf-8")

REPEATS = 3
FILLER_POSTS = 400          # добивка к 103 голдсетовым -> ~500, как боевой батч
PAUSE = 5


def build_filler(target_posts: int):
    """Случайные ячейки из БД как балласт. Только чтение — ничего не пишем."""
    with UnitOfWork() as uow:
        rows = list(uow.session.execute(
            select(AuthorMonth.id, AuthorMonth.author_id, AuthorMonth.year_month, AuthorMonth.post_count)
            .where(AuthorMonth.post_count.between(25, 70))
            .order_by(func.random()).limit(40)))
    picked, total = [], 0
    for r in rows:
        if total >= target_posts:
            break
        picked.append((r.id, r.author_id, r.year_month, 0, 0))
        total += r.post_count
    return batch_posts_by_author_months(picked)


def main():
    cells, gold = load_gold()
    prompt = load_prompt(PROMPTS["v3"])
    filler = build_filler(FILLER_POSTS)
    n_filler = sum(len(c["posts"]) for c in filler)
    print(f"голдсет: {len(cells)} ячеек / {len(gold)} постов; балласт: {len(filler)} ячеек / {n_filler} постов")

    runs = {"solo": [], "batch": [], "bigbatch": []}
    for rep in range(1, REPEATS + 1):
        for mode in runs:
            if mode == "solo":
                tags = {}
                for cell in cells:
                    tags.update(ask([cell], prompt))
                    time.sleep(PAUSE)
            elif mode == "batch":
                tags = ask(cells, prompt)
            else:
                tags = ask(cells + filler, prompt)
            r = score_local(tags, gold)
            runs[mode].append(r)
            print(f"[rep {rep}] {mode:<9} строго {r['strict_pct']:>5}%  недобор {r['undershoot']:>2}  "
                  f"ложных {r['false_harsh']:>2}  потеряно {r['dropped']:>3}")
            time.sleep(PAUSE)

    print("\n" + "=" * 74)
    print(f"{'режим':<10} {'строго ср.':>11} {'размах':>14} {'недобор':>16} {'потеряно':>12}")
    for mode, rs in runs.items():
        strict = [r["strict_pct"] for r in rs]
        under = [r["undershoot"] for r in rs]
        drop = [r["dropped"] for r in rs]
        print(f"{mode:<10} {statistics.mean(strict):>10.1f}% "
              f"{min(strict):>8.1f}-{max(strict):<5.1f} "
              f"{statistics.mean(under):>10.1f} ({min(under)}-{max(under)}) "
              f"{statistics.mean(drop):>8.1f}")


def score_local(tags, gold):
    from experiments.goldset_prompt_ab import score
    return score(tags, gold)


if __name__ == "__main__":
    main()
