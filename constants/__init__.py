"""Re-export so that `import constants; constants.X` works.

general.py: shared settings (API key limits, characters to tokens); posts.py:
the posts pass; cut.py: cutting topics into suggestions; news.py: crawling
site news for the patchnote corpus; patchnote.py, embeddings.py,
find_candidates.py, score_pairs.py, judge.py: the later architect stages.
Names are listed explicitly so grep shows which file a constant lives in.
"""
from constants.posts import (
    LLM_MODEL,
    SLM_MODEL,
    OR_MODEL,
    NIM_MODEL,
    LLM_TOKENS_INPUT,
    LLM_TOKENS_OUTPUT,
    SLM_TOKENS_INPUT,
    SLM_TOKENS_OUTPUT,
    SLM_TPM_INPUT,
    PROMPT_TOKENS,
    REQUEST_TIMEOUT_MS,
    REQUEST_TIMEOUT_MS_LLM,
    REQUEST_TIMEOUT_MS_SLM,
    PACE_MARGIN,
    LLM_CELLS_PER_REQUEST,
    SLM_CELLS_PER_REQUEST,
    SLM_WORKERS,
    LOST_POSTS_PERCENT,
    MAX_PART_RETRIES,
    PART_DEADLINE_MIN_LLM,
    PART_DEADLINE_MIN_SLM,
    SWEEPER_TIMER_MIN,
    SWEEPER_POLL_SEC,
    FAILS_BEFORE_SLEEP,
    SLEEP_AFTER_FAILS_SEC,
)
from constants.general import (
    GEMMA_MODEL,
    GEMMA_TPM_INPUT,
    GEMMA_RPD,
    GEMMA_RPM,
    CHARS_PER_TOKEN_RU,
    CHARS_PER_TOKEN_EN,
    AI_FAILS_BEFORE_SLEEP,
    AI_SLEEP_AFTER_FAILS_SEC,
)
from constants.cut import (
    SUG_CATS,
    SUG_CATS_BY_FORUM,
    MAX_CUT_RETRIES,
    CUT_GEMMA_MAX_RETRIES,
    CUT_FLASH_TOKENS_INPUT,
    CUT_FLASH_TOKENS_OUTPUT,
    CUT_FLASH_WORKERS,
    CUT_FLASH_TPM_INPUT,
    CUT_FLASH_RPM,
    CUT_DEADLINE_MIN,
    CUT_SWEEPER_POLL_SEC,
    CUT_FAILS_BEFORE_SLEEP,
    CUT_SLEEP_AFTER_FAILS_SEC,
    CUT_TOKENS_INPUT,
    CUT_TOKENS_OUTPUT,
    CUT_WORKERS,
    CUT_REQUEST_TIMEOUT_MS,
    CUT_PROMPT_TOKENS,
    CUT_TOKENS_PER_IMAGE,
    CUT_IMAGE_MAX_SIDE,
    CUT_IMAGE_QUALITY,
    CUT_IMAGE_TIMEOUT_SEC,
    CUT_OUTPUT_BASE,
    CUT_OUTPUT_PER_CHAR,
)
from constants.judge import (
    MAX_JUDGE_RETRIES,
    JUDGE_BATCH_SIZE,
    JUDGE_DEADLINE_MIN,
    JUDGE_SWEEPER_POLL_SEC,
    OR_JUDGE_WORKERS,
    OR_TOKENS_OUTPUT,
    OR_REQUEST_TIMEOUT_SEC,
    OR_RETRY_BUDGET_SEC,
    NIM_JUDGE_WORKERS,
    NIM_TOKENS_OUTPUT,
    NIM_REQUEST_TIMEOUT_SEC,
    NIM_RETRY_BUDGET_SEC,
)
from constants.patchnote import (
    PATCH_CATS,
    PATCH_TAG,
    PATCH_WORKERS,
    PATCH_REQUEST_TIMEOUT_MS,
    PATCH_SLEEP_SEC,
    MAX_UPDATE_RETRIES,
    PATCH_DEADLINE_MIN,
    PATCH_SWEEPER_POLL_SEC
)
from constants.embeddings import (
    EMBED_MODEL,
    EMBED_PROMPT,
    EMBED_DB_BATCH,
    EMBED_GPU_BATCH,
)
from constants.score_pairs import (
    SCORE_MODEL,
    SCORE_MODEL_NF4,
    SCORE_INSTRUCT,
    SCORE_MAX_LEN,
    SCORE_GPU_BATCH,
    SCORE_LEN_STEP,
    SCORE_DB_BATCH,
    SCORE_MIN_CE,
    SCORE_JUDGE_MIN,
    SCORE_DONE_MIN,
)
from constants.find_candidates import (
    CAND_RERANK_MODEL,
    CAND_RERANK_MAX_LEN,
    CAND_RERANK_GPU_BATCH,
    CAND_KEEP,
    CAND_MIN_CE,
)
from constants.news import (
    NEWS_SITE,
    NEWS_LIST_PATH,
    NEWS_PAGE_PATH,
    NEWS_ARTICLE_PATH,
    NEWS_PAUSE_SEC,
    NEWS_TIMEOUT,
    NEWS_TRIES,
    NEWS_MAX_PAGES,
    NEWS_UA,
    NEWS_STATIC,
    NEWS_SEL_TITLE,
    NEWS_SEL_TAG,
    NEWS_SEL_DATE,
    NEWS_SEL_BODY,
    NEWS_SEL_BLOCKS,
    NEWS_SEL_DROP,
    NEWS_SEL_IMG,
    NEWS_SEL_CAPTION,
    NEWS_DROP_LINES,
    NEWS_MONTHS,
    NEWS_MONTHS_EN,
)
from constants.db_session import (
ASYNC_POOL_TIMEOUT,
SYNC_POOL_TIMEOUT,
ASYNC_MAX_OVERFLOW,
SYNC_MAX_OVERFLOW,
ASYNC_POOL_SIZE,
SYNC_POOL_SIZE
)
from constants.translation import (
AI_TRANSLATION_BATCH
)