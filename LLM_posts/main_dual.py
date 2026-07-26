"""Оркестратор: Gemini (main.py) крутится циклом, Gemma (main_gemma.py)
поднимается заново каждые 60 секунд как ОДНОРАЗОВЫЙ процесс.

Почему по-разному:
  - Gemini (main.py) — долгоживущий цикл `while True`, обрабатывает ячейки
    подряд, как раньше.
  - Gemma — один запрос идёт 3-4 минуты. Если гнать её последовательным циклом,
    слоты RPM простаивают. Поэтому каждые 60 сек стартует новый one-shot
    (main_gemma отрабатывает ровно один батч и выходит) — процессы идут внахлёст,
    ~3-4 одновременно, пул RPM используется, а не сгорает.

Общий пул мелких ячеек делится атомарно: `select_cells` сразу проставляет
`model` в БД (skip_locked + фильтр `model IS NULL`), одну ячейку заберёт только
один процесс.

Запуск из корня проекта:  python -m LLM_posts.main_dual
Ctrl+C — гасит Gemini и все живые процессы Gemma.
"""
import os
import sys
import time
import subprocess

# корень проекта = родитель папки LLM_posts (чтобы у детей работали
# `import constants` и `from LLM_posts import ...`)
PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

GEMINI_MODULE = "LLM_posts.main"
GEMMA_MODULE = "LLM_posts.main_gemma"
OPENROUTER_MODULE = "LLM_posts.main_openrouter"   # та же Gemma через OpenRouter (отдельная квота)

SPAWN_INTERVAL = 60          # сек между запусками нового Gemma-процесса
GEMMA_NO_CELLS = 3           # код возврата main_gemma/main_openrouter: свободных ячеек не осталось
POLL = 5                     # сек, шаг ожидания Gemini


def launch(module: str) -> subprocess.Popen:
    return subprocess.Popen([sys.executable, "-m", module], cwd=PROJECT_ROOT)


def main():
    gemini = launch(GEMINI_MODULE)
    print(f"[dual] gemini запущен (pid={gemini.pid}), цикл")

    gemma_procs: list[subprocess.Popen] = []
    gemma_drained = False          # пул Gemma-ячеек исчерпан
    gemini_reported = False        # уже напечатали, что Gemini завершился
    last_spawn = 0.0

    # OpenRouter-полоса: та же Gemma, тянет из ТОГО ЖЕ пула мелких ячеек (тег
    # 'openrouter_gemma'), атомарно не пересекается с прямой Gemma. Своя каденция.
    or_procs: list[subprocess.Popen] = []
    or_drained = False
    last_spawn_or = 0.0

    try:
        while True:
            now = time.time()

            # --- reap: снимаем завершившиеся Gemma-процессы ---
            for p in list(gemma_procs):
                code = p.poll()
                if code is None:
                    continue
                gemma_procs.remove(p)
                print(f"[dual] gemma(pid={p.pid}) завершился (код {code})")
                # "нет ячеек" считаем настоящим исчерпанием только когда в полёте
                # никого нет — иначе кто-то из живых может вернуть ячейку в пул
                if code == GEMMA_NO_CELLS and not gemma_procs:
                    gemma_drained = True

            # --- spawn: каждые 60 сек поднимаем новый one-shot Gemma ---
            if not gemma_drained and now - last_spawn >= SPAWN_INTERVAL:
                p = launch(GEMMA_MODULE)
                gemma_procs.append(p)
                last_spawn = now
                print(f"[dual] gemma one-shot запущен (pid={p.pid}), в полёте: {len(gemma_procs)}")

            # --- reap OpenRouter-полосы ---
            for p in list(or_procs):
                code = p.poll()
                if code is None:
                    continue
                or_procs.remove(p)
                print(f"[dual] openrouter(pid={p.pid}) завершился (код {code})")
                if code == GEMMA_NO_CELLS and not or_procs:
                    or_drained = True

            # --- spawn OpenRouter one-shot ---
            if not or_drained and now - last_spawn_or >= SPAWN_INTERVAL:
                p = launch(OPENROUTER_MODULE)
                or_procs.append(p)
                last_spawn_or = now
                print(f"[dual] openrouter one-shot запущен (pid={p.pid}), в полёте: {len(or_procs)}")

            # --- состояние Gemini ---
            gemini_alive = gemini.poll() is None
            if not gemini_alive and not gemini_reported:
                print(f"[dual] gemini завершился (код {gemini.returncode})")
                gemini_reported = True

            # --- условие полной остановки ---
            if (not gemini_alive and gemma_drained and not gemma_procs
                    and or_drained and not or_procs):
                print("[dual] всё обработано, выхожу")
                break

            time.sleep(POLL)
    except KeyboardInterrupt:
        print("\n[dual] Ctrl+C — гашу gemini и все процессы gemma/openrouter")
        procs = [gemini] + gemma_procs + or_procs
        for p in procs:
            if p.poll() is None:
                p.terminate()
        for p in procs:
            try:
                p.wait(timeout=10)
            except subprocess.TimeoutExpired:
                p.kill()
        print("[dual] остановлено")


if __name__ == "__main__":
    main()
