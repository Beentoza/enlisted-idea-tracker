import argparse
import asyncio

from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine

from database.factory import DATABASE_URI


BACKFILL = text("""
    WITH batch AS (
        SELECT id FROM suggestions
        WHERE id > CAST(:after_id AS bigint)
        ORDER BY id
        LIMIT :batch_size
    ), written AS (
        UPDATE suggestions AS s
        SET embedding_i8 = CASE
                WHEN s.embedding_i8 IS NULL THEN pack_suggestion_embedding(s.embedding)
                ELSE s.embedding_i8 END,
            qwen_embedding_i8 = CASE
                WHEN s.qwen_embedding_i8 IS NULL THEN pack_suggestion_embedding(s.qwen_embedding)
                ELSE s.qwen_embedding_i8 END
        FROM batch
        WHERE s.id = batch.id
          AND ((s.embedding IS NOT NULL AND s.embedding_i8 IS NULL)
            OR (s.qwen_embedding IS NOT NULL AND s.qwen_embedding_i8 IS NULL))
        RETURNING s.id
    )
    SELECT max(batch.id) AS last_id, count(*) AS examined,
           (SELECT count(*) FROM written) AS updated
    FROM batch
""")

VERIFY = text("""
    SELECT count(*) FILTER (WHERE (cardinality(embedding) + 4)
                                 IS DISTINCT FROM octet_length(embedding_i8)) AS frida_mismatched,
           count(*) FILTER (WHERE (cardinality(qwen_embedding) + 4)
                                 IS DISTINCT FROM octet_length(qwen_embedding_i8)) AS qwen_mismatched
    FROM suggestions
""")


async def backfill(batch_size):
    engine = create_async_engine(DATABASE_URI)
    examined = updated = 0
    last_id = -2**31 - 1
    try:
        while True:
            async with engine.begin() as conn:
                await conn.execute(text("SET LOCAL lock_timeout = '3s'"))
                batch = (await conn.execute(BACKFILL, {
                    "after_id": last_id, "batch_size": batch_size,
                })).one()
            if batch.last_id is None:
                break

            last_id = batch.last_id
            examined += batch.examined
            updated += batch.updated
            if examined % (10 * batch_size) == 0:
                print(f"Examined {examined:,}, packed {updated:,}, last id {last_id}", flush=True)

        async with engine.connect() as conn:
            coverage = (await conn.execute(VERIFY)).one()
        if coverage.frida_mismatched or coverage.qwen_mismatched:
            raise RuntimeError(f"Mismatched packed vector sizes after backfill: {coverage}")
        print(f"Complete: examined {examined:,}, packed {updated:,}", flush=True)
    finally:
        await engine.dispose()


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--batch-size", type=int, default=512)
    args = parser.parse_args()
    if args.batch_size < 1:
        parser.error("--batch-size must be positive")
    asyncio.run(backfill(args.batch_size))
