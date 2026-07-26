"""Диагностика: тот же промпт/окна, что и в test_srach_llm.py, но СИЛЬНАЯ модель
(gemini-2.5-pro) и ФИКСИРОВАННЫЕ темы, где правильный ответ известен нам глазами.

Цель — отделить "модель слаба" от "задача поставлена плохо". flash-lite на
стратифицированной выборке поставил is_srach=True на 30/30 тем (бесполезный
классификатор). Тут прогоняем 5 калибровочных тем через сильную модель и смотрим,
различает ли ОНА горячее и холодное.

Результаты пишем в отдельный файл, flash-lite прогон не трогаем.

Запуск:  .\\.venv\\Scripts\\python.exe test_srach_strong.py
"""
import json
import sys
import time

import requests

sys.stdout.reconfigure(encoding="utf-8")

# запуск из подпапки tests/: добавляем корень проекта в sys.path, чтобы
# резолвились database.* и соседние корневые модули
import os
_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, _ROOT)

from test_srach_llm import (
    AI_KEY,
    fetch_topic,
    chunk_posts,
    build_prompt,
)
from database.uow import UnitOfWork
from sqlalchemy import text

MODEL_HINT = "gemini-2.5-pro"
BUDGET_USD = 1.50

# Калибровочные темы с известной нам "истиной" (см. таблицу в обсуждении).
# (topic_id, что мы ожидаем глазами)
FIXED_TOPICS = [
    (163791, "НЕ срач — шуточный фанфик, один незлой укол"),
    (12355,  "НЕ срач? — самый низ распределения, 'Ап танков'"),
    (24370,  "скорее НЕ срач — flash-lite галлюцинировал James_Grove"),
    (142930, "срач есть, но flash-lite переврал участников"),
    (166987, "СРАЧ — реально горячая, код и flash-lite согласны"),
]


def resolve_strong_model():
    resp = requests.get(
        "https://openrouter.ai/api/v1/models",
        headers={"Authorization": f"Bearer {AI_KEY}"},
        timeout=30,
    )
    resp.raise_for_status()
    matches = [
        m for m in resp.json()["data"]
        if MODEL_HINT in m["id"] and "gemma" not in m["id"] and "lite" not in m["id"]
    ]
    if not matches:
        raise RuntimeError(f"Не нашёл модель по подстроке '{MODEL_HINT}'")
    matches.sort(key=lambda m: len(m["id"]))
    chosen = matches[0]
    price_in = float(chosen["pricing"]["prompt"]) * 1_000_000
    price_out = float(chosen["pricing"]["completion"]) * 1_000_000
    print(f"Модель: {chosen['id']}  (вход ${price_in:.3f}/1M, выход ${price_out:.3f}/1M)")
    return chosen["id"], price_in, price_out


def call_model(model_slug, prompt):
    resp = requests.post(
        "https://openrouter.ai/api/v1/chat/completions",
        headers={"Authorization": f"Bearer {AI_KEY}"},
        json={
            "model": model_slug,
            "messages": [{"role": "user", "content": prompt}],
            "response_format": {"type": "json_object"},
            "temperature": 0,
        },
        timeout=120,
    )
    resp.raise_for_status()
    data = resp.json()
    usage = data.get("usage", {})
    content = data["choices"][0]["message"]["content"]
    try:
        verdict = json.loads(content)
    except json.JSONDecodeError as e:
        print(f"    [WARN] невалидный JSON ({e}). raw: {content[:300]!r}")
        verdict = None
    return verdict, usage


def get_hotness(session, topic_id):
    row = session.execute(
        text("SELECT hotness_score FROM hotness WHERE topic_id = :t"),
        {"t": topic_id},
    ).first()
    return row.hotness_score if row else None


def main():
    model_slug, price_in, price_out = resolve_strong_model()
    print(f"Калибровочных тем: {len(FIXED_TOPICS)} (фиксированные, не случайные)")
    if input("Продолжить и потратить реальные деньги? [y/N] ").strip().lower() != "y":
        print("Отменено.")
        return

    results = []
    spent = 0.0
    with UnitOfWork() as uow:
        for topic_id, expected in FIXED_TOPICS:
            if spent >= BUDGET_USD:
                print(f"Бюджет ${BUDGET_USD} исчерпан.")
                break
            title, posts = fetch_topic(uow.session, topic_id)
            hotness_score = get_hotness(uow.session, topic_id)
            if not posts:
                print(f"  {topic_id}: постов нет, пропуск")
                continue
            windows = chunk_posts(posts)
            hs = f"{hotness_score:.2f}" if hotness_score is not None else "?"
            print(f"\n  {topic_id} [{title[:45]}] hotness={hs}, {len(posts)} постов, {len(windows)} окон")
            print(f"    ожидаем: {expected}")

            window_results = []
            for w in windows:
                if spent >= BUDGET_USD:
                    break
                prompt = build_prompt(title, w, len(posts), len(windows))
                verdict, usage = call_model(model_slug, prompt)
                cost = (
                    usage.get("prompt_tokens", 0) * price_in
                    + usage.get("completion_tokens", 0) * price_out
                ) / 1_000_000
                spent += cost
                if verdict is None:
                    time.sleep(0.5)
                    continue
                window_results.append({"post_range": [w[0]["n"], w[-1]["n"]], **verdict})
                conflict_authors = verdict.get("conflict_authors") or []
                authors = ", ".join(
                    f"{a.get('author')}({','.join(str(n) for n in a.get('evidence_posts') or [])})"
                    for a in conflict_authors
                )
                flag = "True " if verdict.get("is_srach") else "False"
                print(
                    f"    окно #{w[0]['n']}-#{w[-1]['n']}: is_srach={flag} conf={verdict.get('confidence')} "
                    f"участники=[{authors}]"
                )
                print(f"      reasoning: {verdict.get('reasoning')}")
                print(f"      (${cost:.5f}, итого ${spent:.4f})")
                time.sleep(0.5)

            if not window_results:
                continue
            flagged = sum(1 for wr in window_results if wr.get("is_srach"))
            frac = flagged / len(window_results)
            print(f"    ИТОГ: {flagged}/{len(window_results)} окон-срач (доля {frac:.2f})")
            results.append({
                "topic_id": topic_id,
                "title": title,
                "expected": expected,
                "hotness_score": hotness_score,
                "n_posts": len(posts),
                "n_windows": len(window_results),
                "srach_window_fraction": frac,
                "any_srach": flagged > 0,
                "windows": window_results,
            })

    out_path = os.path.join(_ROOT, "test_results", "srach_strong_test_results.json")
    with open(out_path, "w", encoding="utf-8") as f:
        json.dump(results, f, ensure_ascii=False, indent=2)
    print(f"\nГотово. Потрачено ~${spent:.4f}. Результаты: {out_path}")


if __name__ == "__main__":
    main()
