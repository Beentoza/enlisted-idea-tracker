from pathlib import Path

from alembic import command
from alembic.config import Config

from helpers.logger import internal_logger as logger

_ALEMBIC_INI = Path(__file__).resolve().parent.parent / "alembic.ini"


def run_migrations() -> None:
    """Run Alembic migrations up to head, synchronously.

    Alembic owns the schema, not create_all. Idempotent: does nothing if the
    database is already at head. Call it before the crawl starts.
    """
    command.upgrade(Config(str(_ALEMBIC_INI)), "head")
    logger.info("Alembic migrations at head")


if __name__ == "__main__":
    run_migrations()
