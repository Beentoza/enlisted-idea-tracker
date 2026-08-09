GEMINI_TOKENS_INPUT = 48_376
GEMINI_TOKENS_OUTPUT = 9_000
GEMMA_TOKENS_OUTPUT = 6_000

GEMMA_TPM_INPUT = 14_500 # minute input-token window of the key; _tpm_reserve sleeps on it
PACE_MARGIN = 0.85 # taking only 85% of input tokens, to not get a input tokens limit sometimes cells can have more than
#
PROMPT_TOKENS = 4450

GEMMA_TOKENS_INPUT = 9_093

REQUEST_TIMEOUT_MS_FLASH = 120 * 1000
REQUEST_TIMEOUT_MS_GEMMA = 600 * 1000
REQUEST_TIMEOUT_MS = 15 * 60 * 1000

# how many cells going in model per request
GEMINI_CELLS_PER_REQUEST = 1
GEMMA_CELLS_PER_REQUEST = 2
GEMMA_WORKERS = 4 # how many gemma will have separated workers, working simultaneously.
# I chose 4 because it generating answer for 3-4 minutes

LOST_POSTS_PERCENT = 6 # if cell had lost some posts, it will abandon her and mark her as "bad".
# This constant decides, how many posts in percents should be lost to abandon cell

MAX_PART_RETRIES = 4 # how many times should we retry, before fully abandoning cell.
# example: some cells always will get a failed status, f.e. of content inside.
# I got it once when in cell were messages about fanfics

# how much model can work before define her as "Froze"
PART_DEADLINE_MIN_FLASH = 10
PART_DEADLINE_MIN_GEMMA = 30


SWEEPER_TIMER_MIN = 60 # after how much time we should empty a cell if it didn't get any status
SWEEPER_POLL_SEC = 5 * 60 # how often we should check for cells which didn't get status
