import time

from sentence_transformers import SentenceTransformer

import constants
from helpers.logger import internal_logger as logger


def load_model() -> SentenceTransformer:
    t0 = time.perf_counter()
    model = SentenceTransformer(constants.EMBED_MODEL, device="cuda")
    logger.info(f"{constants.EMBED_MODEL} loaded in {time.perf_counter() - t0:.1f} s")
    return model


def encode(model: SentenceTransformer, texts: list[str]):
    return model.encode(
        texts,
        prompt_name=constants.EMBED_PROMPT,
        normalize_embeddings=True,
        batch_size=constants.EMBED_GPU_BATCH,
        convert_to_numpy=True,
        show_progress_bar=False,
    )
