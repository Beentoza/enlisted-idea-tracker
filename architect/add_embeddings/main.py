import argparse
import sys
import time

import torch
from sentence_transformers import SentenceTransformer

from database.db_functions import db_patchnote, db_suggestion
from database.uow import UnitOfWork
from helpers.logger import internal_logger as logger

MODEL_NAME = "ai-forever/FRIDA"
PROMPT = "paraphrase"

DB_BATCH = 512
GPU_BATCH = 128

TARGETS = {
    "patch_notes": db_patchnote,
    "suggestions": db_suggestion,
}


def pick_device(requested):
    if requested:
        return requested
    if torch.cuda.is_available():
        logger.info(f"cuda is here: {torch.cuda.get_device_name(0)}")
        return "cuda"
    logger.warning("no cuda, falling back to cpu")
    return "cpu"


def load_model(device):
    t0 = time.perf_counter()
    model = SentenceTransformer(MODEL_NAME, device=device)
    logger.info(f"{MODEL_NAME} loaded on {device} in {time.perf_counter() - t0:.1f} s")
    return model


def fetch_batch(db, size):
    with UnitOfWork() as uow:
        return db.get_unembedded(uow.session, size)


def save_batch(db, ids, vectors):
    rows = [{"id": row_id, "embedding": vector.tolist()}
            for row_id, vector in zip(ids, vectors)]
    with UnitOfWork() as uow:
        return db.set_embeddings(uow.session, rows)


def embed_table(model, table, db_batch, gpu_batch):
    db = TARGETS[table]
    done = 0
    t0 = time.perf_counter()

    while True:
        rows = fetch_batch(db, db_batch)
        if not rows:
            break

        ids = [row[0] for row in rows]
        texts = [row[1] for row in rows]

        vectors = model.encode(
            texts,
            prompt_name=PROMPT,
            normalize_embeddings=True,
            batch_size=gpu_batch,
            convert_to_numpy=True,
            show_progress_bar=False,
        )
        if len(vectors) != len(ids):
            raise RuntimeError(f"{table}: {len(ids)} ids against {len(vectors)} vectors")

        save_batch(db, ids, vectors)
        done += len(ids)
        speed = done / (time.perf_counter() - t0)
        logger.info(f"{table}: {done} embedded, {speed:.0f} rows/s")

    logger.success(f"{table}: done, {done} rows in {time.perf_counter() - t0:.1f} s")
    return done


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--table", choices=[*TARGETS, "all"], default="all")
    parser.add_argument("--db-batch", type=int, default=DB_BATCH)
    parser.add_argument("--gpu-batch", type=int, default=GPU_BATCH)
    parser.add_argument("--device", choices=["cuda", "cpu"], default=None)
    args = parser.parse_args()

    tables = list(TARGETS) if args.table == "all" else [args.table]
    model = load_model(pick_device(args.device))

    for table in tables:
        embed_table(model, table, args.db_batch, args.gpu_batch)
    return 0


if __name__ == "__main__":
    sys.exit(main())
