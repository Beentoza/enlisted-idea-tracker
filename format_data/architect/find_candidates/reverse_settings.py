"""Settings for the change -> earlier ideas retrieval stage."""

import os

TOP_K = 300  # Per channel, before deduplication.
CHANGE_BATCH = 32
LATE_TOP_K = 30
BGE_MIN_SCORE = 0.003
QWEN_MODEL = "Qwen/Qwen3-Embedding-4B"
QWEN_DIMENSION = 2560
QWEN_MAX_LENGTH = 512
QWEN_GPU_BATCH = 8
QWEN_DB_BATCH = 128
HF_CACHE = os.environ.get("HF_HUB_CACHE", r"F:\Programming\hf_cache")
