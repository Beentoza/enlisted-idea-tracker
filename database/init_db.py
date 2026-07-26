from pathlib import Path

from alembic import command
from alembic.config import Config

from helpers.logger import internal_logger as logger

_ALEMBIC_INI = Path(__file__).resolve().parent.parent / "alembic.ini"


def run_migrations() -> None:
    """Гонит миграции Alembic до head СИНХРОННО (как в AI_Assistant).

    Схемой владеет Alembic, не create_all. Идемпотентно: если БД уже на head —
    ничего не делает. Вызывать до старта краула.
    """
    command.upgrade(Config(str(_ALEMBIC_INI)), "head")
    logger.info("Alembic migrations at head")


if __name__ == "__main__":
    run_migrations()
