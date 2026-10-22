# which models stand behind the roles: LLM is the main band, SLM is the bulk one.
# The only place where a real model name lives — change it here to swap a model.
LLM_MODEL = "models/gemini-3.1-flash-lite"
SLM_MODEL = "models/gemma-4-31b-it"
OR_MODEL = "nvidia/nemotron-3-ultra-550b-a55b:free"
NIM_MODEL = "nvidia/nemotron-3-ultra-550b-a55b"

LLM_TOKENS_INPUT = 48_376
LLM_TOKENS_OUTPUT = 9_000
SLM_TOKENS_OUTPUT = 6_000

SLM_TPM_INPUT = 14_500 # minute input-token window of the key; _tpm_reserve sleeps on it
PACE_MARGIN = 0.85 # taking only 85% of input tokens, to not get a input tokens limit sometimes cells can have more than
#
PROMPT_TOKENS = 4450

SLM_TOKENS_INPUT = 9_093

REQUEST_TIMEOUT_MS_LLM = 120 * 1000
REQUEST_TIMEOUT_MS_SLM = 600 * 1000
REQUEST_TIMEOUT_MS = 15 * 60 * 1000

# how many cells going in model per request
LLM_CELLS_PER_REQUEST = 1
SLM_CELLS_PER_REQUEST = 2
SLM_WORKERS = 4 # how many SLM will have separated workers, working simultaneously.
# I chose 4 because it generating answer for 3-4 minutes

LOST_POSTS_PERCENT = 6 # if cell had lost some posts, it will abandon her and mark her as "bad".
# This constant decides, how many posts in percents should be lost to abandon cell

MAX_PART_RETRIES = 4 # how many times should we retry, before fully abandoning cell.
# example: some cells always will get a failed status, f.e. of content inside.
# I got it once when in cell were messages about fanfics

# how much model can work before define her as "Froze"
PART_DEADLINE_MIN_LLM = 10
PART_DEADLINE_MIN_SLM = 30


FAILS_BEFORE_SLEEP = 10 # how many failed requests in a row mean the api is down and
# not just busy. Before that the cycle raised and killed the whole run, now it sleeps
SLEEP_AFTER_FAILS_SEC = 60 * 30 # a http error costs 20 sec of waiting, so ten of them
# in a row is 200 sec: a proxy blinking for 4 minutes was enough to lose the night

SWEEPER_TIMER_MIN = 60 # after how much time we should empty a cell if it didn't get any status
SWEEPER_POLL_SEC = 5 * 60 # how often we should check for cells which didn't get status
