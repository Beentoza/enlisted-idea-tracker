import time

from format_data.architect.add_embeddings.request_embeddings import load_model, encode
from format_data.architect.add_embeddings.route_embeddings import save_embeddings
from format_data.architect.add_embeddings.select_embeddings import unembedded_rows
from database.db_functions import db_patchnote, db_suggestion
from helpers.logger import internal_logger as logger


def launch_table(model, table: str, db) -> int:
    logger.info(f"{table} started work")
    done = 0
    t0 = time.perf_counter()

    while True:
        rows = unembedded_rows(db)
        if not rows:
            break

        ids = [row[0] for row in rows]
        texts = [row[1] for row in rows]
        save_embeddings(db, ids, encode(model, texts))

        done += len(ids)
        speed = done / (time.perf_counter() - t0)
        logger.info(f"{table}: {done} embedded, {speed:.0f} rows/s")

    logger.success(f"{table}: done, {done} rows in {time.perf_counter() - t0:.1f} s")
    return done


def router() -> None:
    logger.info("Router started work")
    model = load_model()
    launch_table(model, "patch_notes", db_patchnote)
    launch_table(model, "suggestions", db_suggestion)


if __name__ == "__main__":
    router()