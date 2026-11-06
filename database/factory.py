import os
from pathlib import Path

from dotenv import load_dotenv
from sqlalchemy.ext.asyncio import create_async_engine, async_sessionmaker

from helpers.logger import internal_logger as logger, LOG_LEVEL

# Load .env from the project root so the engine is self-contained.
env_path = Path(__file__).resolve().parent.parent / ".env"
load_dotenv(dotenv_path=env_path)

# Postgres via psycopg3 (a synchronous driver: the crawler is single-threaded and uses requests).
#   DATABASE_URI=postgresql+psycopg://user:pass@localhost:5432/forum_statistic
DATABASE_URI = os.getenv("DATABASE_URI")
if not DATABASE_URI:
    raise RuntimeError(
        "DATABASE_URI is not set. Add a line like this to .env: "
        "postgresql+psycopg://user:pass@localhost:5432/forum_statistic"
    )

echo = LOG_LEVEL == "DEBUG"

# A deliberately simple engine for the crawler: one session at a time, batch writes.
# Async and a large pool are not needed here.
# expire_on_commit=False: objects stay loaded after commit() (no extra DB round
# trip on every attribute access). autoflush=False: we decide when to flush,
# so a batch of hundreds of posts goes out at once rather than row by row.



def create_session_factory(pool_size, max_overflow, pool_timeout):
    try:
        engine = create_async_engine(
            DATABASE_URI,
            echo=echo,
            pool_size=pool_size,
            max_overflow=max_overflow,
            pool_timeout=pool_timeout,
            pool_pre_ping=True,  # revalidate the connection before handing it out (long runs drop idle ones)
            pool_recycle=1800,  # recreate connections every 30 min
            connect_args={
                # shows up in pg_stat_activity instead of an empty application_name,
                # so when debugging locks it is clear whose backend this is.
                "server_settings": {
                    "application_name": "forum_statistic_crawler",
                # Server-side timeouts (ms), set on every connection.
                #  - idle_in_transaction_session_timeout=60s: Postgres itself closes a
                #    transaction left 'idle in transaction' for over a minute (e.g. the
                #    process hung in Python), so a stuck process cannot block the database.
                #  - lock_timeout=10s: fail with an error instead of waiting forever for a lock.
                # statement_timeout is deliberately not set: pre_run runs large UPDATEs
                # over the whole posts table, which can legitimately take longer than
                # any "reasonable" limit; a global cap would kill it.
                    "idle_in_transaction_session_timeout": "60000",
                    "lock_timeout": "10000",
                },
            },
        )
        SessionLocal = async_sessionmaker(bind=engine, expire_on_commit=False, autoflush=False)
        logger.info(f"Postgres engine ready: {engine.url.host}/{engine.url.database}")
        return engine, SessionLocal

    except Exception as e:
        logger.error(f"Error when trying to create engine: {e}")
        raise
