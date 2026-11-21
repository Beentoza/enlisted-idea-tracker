"""Cutting topics into suggestions (architect pipeline)."""

# Categories of the suggestions section, taken from forum-ru.enlisted.net/site.json:
#   57 Suggestions -> 58 Battle Rating, 59 Maps, 60 Vehicles, 61 Weapons, 62 Other
#   63 Archive     -> 12 Suggestions (Archive)
# The database has no category names (only topics.category_id), so the list
# comes from the forum itself rather than from guessing by titles.
SUG_CATS = (12, 58, 59, 60, 61, 62)
SUG_CATS_BY_FORUM = {"ru": SUG_CATS, "en": (8, 57, 58, 59, 60, 61, 62)}

# How many times a topic is sent to the model before it is given up; the
# selector stops taking a topic once cut_retries reaches this cap.
MAX_CUT_RETRIES = 6
CUT_GEMMA_MAX_RETRIES = 4
CUT_FLASH_TOKENS_INPUT = 235_000
CUT_FLASH_TOKENS_OUTPUT = 9_000
CUT_FLASH_WORKERS = 2
CUT_FLASH_TPM_INPUT = 237_500
CUT_FLASH_RPM = 15

# Age of an abandoned claim before cleanup. Live local tasks are excluded.
CUT_DEADLINE_MIN = 15

CUT_SWEEPER_POLL_SEC = 5 * 60

# How many requests in a row must fail before we assume the API itself is down,
# not this topic. The worker then sleeps instead of aborting the run, so a short
# proxy outage does not kill an unattended run.
CUT_FAILS_BEFORE_SLEEP = 10
# Live tasks retain their claims through waits and API retries.
CUT_SLEEP_AFTER_FAILS_SEC = 60 * 30


# Limits of one request, which is one topic (there is no batching). Input is kept
# well above the typical size because the longest topics are much longer.
CUT_TOKENS_INPUT = 9_000
# Output is kept tight on purpose: when the model loops, it generates right up to
# the cap, so a higher cap makes every such failure more expensive. The value
# still leaves room for the longest legitimate answers of the current prompt.
CUT_TOKENS_OUTPUT = 3_000

# Workers do not speed up the run, the quota limits it. They protect against the
# tail: most answers take seconds, but a single request can hang for many minutes.
CUT_WORKERS = 16
CUT_REQUEST_TIMEOUT_MS = 2 * 60 * 1000

# Size of architect/separate_suggestions/cut_prompt_en.txt. Recompute it when the
# prompt changes: without batching the prompt is about three quarters of a request.
CUT_PROMPT_TOKENS = 1_650

CUT_TOKENS_PER_IMAGE = 270
CUT_IMAGE_MAX_SIDE = 1000
CUT_IMAGE_QUALITY = 80
CUT_IMAGE_TIMEOUT_SEC = 20

# Predicted answer length: tokens = BASE + PER_CHAR * body characters.
# BASE is set well above the fitted value so that topics with unusually many
# suggestions are not underestimated.
CUT_OUTPUT_BASE = 500
CUT_OUTPUT_PER_CHAR = 0.048
