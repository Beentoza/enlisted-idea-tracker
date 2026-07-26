GEMINI_TOKENS_INPUT = 180_000
GEMINI_TOKENS_OUTPUT = 18_000
GEMMA_TOKENS_INPUT = 13_000
GEMMA_TOKENS_OUTPUT = 6_000

OPENROUTER_TOKENS_INPUT = 200_000    # контекст 262k, держим запас
OPENROUTER_TOKENS_OUTPUT = 30_000    # потолок 262k, но выход — узкое место качества; консервативно, как крупный Lite-батч

# --- OpenRouter-полоса GEMMA (та же модель, отдельная забитая квота) ---
# Замер доступности 07-23: 2/6 запросов проходят (~33%), остальное 429 upstream (Google AI
# Studio, пул общий на всех юзеров OpenRouter). Пул ОТДЕЛЬНЫЙ от твоего GOOGLE_API_KEY ->
# аддитивная бесплатная полоса. Качество = боевой батч-Gemma (91.3%), движок тот же.
# Полоса РВАНАЯ: обязателен ретрай на 429 (зашит в LLM_requests.compress_openrouter).
# Бюджет держим как у Gemma (тот же движок -> те же дропы); ключ .env->AI_KEY, прокси НЕ нужен.
OPENROUTER_GEMMA_MODEL = "google/gemma-4-31b-it:free"
OPENROUTER_GEMMA_TOKENS_INPUT = 13_000
OPENROUTER_GEMMA_TOKENS_OUTPUT = 6_000

# --- OpenRouter-полоса NEMOTRON (независимый провайдер Nvidia, НЕ Google) ---
# Причина замены gemma:free: её апстрим — Google AI Studio, общий бесплатный пул OpenRouter
# забит наглухо (замер 07-23: 0/6 проходит, сплошной 429). nemotron крутится на Nvidia ->
# не задевает Google-пул, живой в ту же секунду (спот-чек 07-23: 200 OK). Качество ниже
# боевой Gemma (ручное судейство: 83.5% строго vs 94.2%, шумнее, +ложные) -> место полосы:
# массовые/средние ячейки, разгрузить Google-бюджет; не качество-критичное.
# Бюджеты входа/выхода — по замеру probe_nemotron.py (порог дропа авторов + max_tokens).
# Замер батч-порога 07-23 (probe_nemotron.py): вход ~15k = 6/6 ячеек без дропа;
# вход ~25k = 4/5 (роняет целого автора). Ограничитель — суммарный ОБЪЁМ батча, не число
# авторов и не выход (выход экономный: ~2.9k на 5 авторов, finish=stop, обрывов нет).
# Держим бюджет как у Gemma (13k) с запасом до безопасных ~15k. Выход 6k — с большим
# запасом (реальный ~3k), оставлен для арифметики упаковщика.
OPENROUTER_NEMOTRON_MODEL = "nvidia/nemotron-3-super-120b-a12b:free"
OPENROUTER_NEMOTRON_TOKENS_INPUT = 13_000
OPENROUTER_NEMOTRON_TOKENS_OUTPUT = 6_000