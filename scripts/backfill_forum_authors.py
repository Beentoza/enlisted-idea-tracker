import json
import os
from pathlib import Path
from time import monotonic

from dotenv import load_dotenv
from sqlalchemy import create_engine, text


def fill_batch(conn, table, after, batch_size=5000):
    if table not in ("topics", "posts"):
        raise ValueError(table)
    key = "topic_id" if table == "topics" else "id"
    ids = conn.execute(
        text(f"SELECT {key} FROM {table} WHERE {key} > :after ORDER BY {key} LIMIT :size"),
        {"after": after, "size": batch_size},
    ).scalars().all()
    if not ids:
        return None, 0
    last = ids[-1]
    result = conn.execute(
        text(f"UPDATE {table} t SET author_id = u.id FROM users u "
             f"WHERE t.{key} > :after AND t.{key} <= :last "
             "AND t.forum = u.forum AND t.author_user_id = u.user_id "
             "AND t.author_id IS DISTINCT FROM u.id"),
        {"after": after, "last": last},
    )
    return last, result.rowcount


def main():
    load_dotenv(Path(__file__).resolve().parents[1] / ".env")
    uri = os.environ.get("DATABASE_URI")
    if not uri:
        raise RuntimeError("DATABASE_URI is missing")
    engine = create_engine(uri, connect_args={"connect_timeout": 10})
    started = monotonic()
    try:
        with engine.connect() as conn:
            if not conn.execute(text("SELECT pg_try_advisory_lock(2026110201)")).scalar_one():
                raise RuntimeError("An author backfill is already running")
            conn.commit()
            try:
                for table in ("topics", "posts"):
                    after = -1
                    total = 0
                    batches = 0
                    print(json.dumps({"table": table, "status": "started"}), flush=True)
                    while True:
                        with conn.begin():
                            conn.execute(text("SET LOCAL lock_timeout = '5s'"))
                            conn.execute(text("SET LOCAL statement_timeout = '60s'"))
                            last, updated = fill_batch(conn, table, after)
                        if last is None:
                            break
                        after = last
                        total += updated
                        batches += 1
                        if batches % 10 == 0:
                            print(json.dumps({"table": table, "last_id": after, "updated": total,
                                              "elapsed_seconds": round(monotonic() - started, 1)}), flush=True)
                    print(json.dumps({"table": table, "status": "complete", "updated": total,
                                      "elapsed_seconds": round(monotonic() - started, 1)}), flush=True)
            finally:
                conn.rollback()
                conn.execute(text("SELECT pg_advisory_unlock(2026110201)"))
                conn.commit()
    finally:
        engine.dispose()


if __name__ == "__main__":
    main()
