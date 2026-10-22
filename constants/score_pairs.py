SCORE_MODEL = "Qwen/Qwen3-Reranker-8B"
SCORE_MODEL_NF4 = r"F:\Programming\hf_cache\qwen3-reranker-8b-nf4"
SCORE_INSTRUCT = ("Determine whether the patch note change (Document) fully fulfills the player request (Query): "
                  "the same object, the same property, the same direction of change")
SCORE_MAX_LEN = 320
SCORE_GPU_BATCH = 8
SCORE_LEN_STEP = 32
SCORE_DB_BATCH = 512

SCORE_MIN_CE = 0.03
SCORE_JUDGE_MIN = 3.0
SCORE_DONE_MIN = 5.0
