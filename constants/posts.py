# Models behind the roles: LLM takes the heavy cells, SLM the bulk of small ones.
# Change a name here to swap the model behind a role.
LLM_MODEL = "models/gemini-3.1-flash-lite"
SLM_MODEL = "models/gemma-4-31b-it"
OR_MODEL = "nvidia/nemotron-3-ultra-550b-a55b:free"
NIM_MODEL = "nvidia/nemotron-3-ultra-550b-a55b"

LLM_TOKENS_INPUT = 48_376
LLM_TOKENS_OUTPUT = 9_000
SLM_TOKENS_OUTPUT = 6_000

SLM_TPM_INPUT = 14_500 # minute input-token window of the key; _tpm_reserve sleeps on it
PACE_MARGIN = 0.85 # use only this share of the window: input is estimated, and a cell can come out heavier
PROMPT_TOKENS = 4450

SLM_TOKENS_INPUT = 9_093

REQUEST_TIMEOUT_MS_LLM = 120 * 1000
REQUEST_TIMEOUT_MS_SLM = 600 * 1000
REQUEST_TIMEOUT_MS = 15 * 60 * 1000

# how many cells go to the model in one request
LLM_CELLS_PER_REQUEST = 1
SLM_CELLS_PER_REQUEST = 2
SLM_WORKERS = 4 # parallel SLM workers: one answer takes minutes, so a single worker leaves the quota idle

LOST_POSTS_PERCENT = 6 # a cell whose answer loses at least this percent of its posts is rejected

MAX_PART_RETRIES = 4 # attempts before a part is given up: some parts fail every time because of their content

# how long a request may run before the model is considered frozen
PART_DEADLINE_MIN_LLM = 10
PART_DEADLINE_MIN_SLM = 30


FAILS_BEFORE_SLEEP = 10 # how many failed requests in a row mean the api is down and
# not just busy; the worker then sleeps instead of killing the run
SLEEP_AFTER_FAILS_SEC = 60 * 30 # failed requests come back fast, so a proxy outage of a few
# minutes is enough to reach FAILS_BEFORE_SLEEP; a long sleep rides it out

SWEEPER_TIMER_MIN = 60 # after how long a claimed cell without a status is released
SWEEPER_POLL_SEC = 5 * 60 # how often to look for such cells
