import asyncio
import time

import constants
import database.factory
from format_data.architect.add_embeddings.request_embeddings import load_model, encode
from format_data.architect.add_embeddings.route_embeddings import save_embeddings
from format_data.architect.add_embeddings.select_embeddings import unembedded_rows
from database.db_functions import db_patchnote, db_suggestion
from helpers.logger import internal_logger as logger


async def launch_table(model, table: str, db, session_local) -> int:
    logger.info(f"{table} started work")
    done = 0
    t0 = time.perf_counter()

    while True:
        rows = await unembedded_rows(db, session_local)
        if not rows:
            break

        ids = [row[0] for row in rows]
        texts = [row[1] for row in rows]
        await save_embeddings(db, ids, encode(model, texts), session_local)

        done += len(ids)
        speed = done / (time.perf_counter() - t0)
        logger.info(f"{table}: {done} embedded, {speed:.0f} rows/s")

    logger.success(f"{table}: done, {done} rows in {time.perf_counter() - t0:.1f} s")
    return done


async def router() -> None:
    engine, session_local = database.factory.create_session_factory(constants.SYNC_POOL_SIZE,constants.SYNC_MAX_OVERFLOW,constants.SYNC_POOL_TIMEOUT)
    try:
        logger.info("Router started work")
        model = load_model()
        await launch_table(model, "patch_notes", db_patchnote, session_local)
        await launch_table(model, "suggestions", db_suggestion, session_local)
    finally:
        await engine.dispose()


if __name__ == "__main__":
    asyncio.run(router())
