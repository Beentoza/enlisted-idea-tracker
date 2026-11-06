"""Persist missing Qwen vectors. Run after migration, before reverse retrieval."""
import asyncio
import constants

import time

import numpy as np

from format_data.architect.find_candidates import reverse_settings as settings
from database.db_functions import db_qwen_embeddings as db
from database.models.PatchNotes import PatchNote
from database.models.Suggestions import Suggestion
from database.factory import create_session_factory
from database.uow import UnitOfWork
from helpers.logger import internal_logger as logger


def load_model():
    import torch
    from sentence_transformers import SentenceTransformer
    from transformers import BitsAndBytesConfig

    model = SentenceTransformer(
        settings.QWEN_MODEL,
        device="cuda",
        cache_folder=settings.HF_CACHE,
        model_kwargs={
            "local_files_only": True,
            "torch_dtype": torch.float16,
            "quantization_config": BitsAndBytesConfig(
                load_in_4bit=True, bnb_4bit_quant_type="nf4",
                bnb_4bit_compute_dtype=torch.float16,
            ),
        },
        tokenizer_kwargs={"local_files_only": True, "padding_side": "left"},
    )
    model.max_seq_length = settings.QWEN_MAX_LENGTH
    return model


async def main():
    engine, session_local = create_session_factory(
        constants.SYNC_POOL_SIZE, constants.SYNC_MAX_OVERFLOW, constants.SYNC_POOL_TIMEOUT,
    )
    try:
        model = None  # Do not occupy the GPU when there is no missing work.
        started = time.perf_counter()
        done = 0
        for table in (Suggestion, PatchNote):
            while True:
                async with UnitOfWork(session_local) as uow:
                    rows = await db.get_unembedded(uow.session, table, settings.QWEN_DB_BATCH)
                if not rows:
                    break
                if model is None:
                    model = load_model()
                vectors = model.encode(
                    [row.text for row in rows], prompt="",
                    normalize_embeddings=True, convert_to_numpy=True,
                    batch_size=settings.QWEN_GPU_BATCH, show_progress_bar=False,
                )
                vectors = np.asarray(vectors, dtype=np.float32)
                if vectors.shape != (len(rows), settings.QWEN_DIMENSION):
                    raise ValueError(f"Unexpected Qwen shape: {vectors.shape}")
                if not np.isfinite(vectors).all() or np.any(np.linalg.norm(vectors, axis=1) == 0):
                    raise ValueError("Invalid Qwen embedding")
                payload = [dict(id=row.id, qwen_embedding=vector.tolist())
                           for row, vector in zip(rows, vectors)]
                async with UnitOfWork(session_local) as uow:
                    await db.set_embeddings(uow.session, table, payload)
                done += len(rows)
                logger.info(f"Qwen {table.__tablename__}: saved {len(rows)} vectors; total {done}")
        logger.success(f"Qwen: {done} vectors in {time.perf_counter() - started:.1f} s")
    finally:
        await engine.dispose()


if __name__ == "__main__":
    asyncio.run(main())
