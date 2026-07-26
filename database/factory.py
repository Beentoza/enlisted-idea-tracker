import os
from pathlib import Path

from dotenv import load_dotenv
from sqlalchemy import create_engine
from sqlalchemy.orm import declarative_base, sessionmaker

from helpers.logger import internal_logger as logger, LOG_LEVEL

# .env рядом, чтобы движок был самодостаточным (как в AI_Assistant / Kaiji).
env_path = Path(__file__).resolve().parent.parent / ".env"
load_dotenv(dotenv_path=env_path)

# Postgres через psycopg3 (СИНХРОННЫЙ драйвер — краулер один поток, requests).
#   DATABASE_URI=postgresql+psycopg://user:pass@localhost:5432/forum_statistic
DATABASE_URI = os.getenv("DATABASE_URI")
if not DATABASE_URI:
    raise RuntimeError(
        "DATABASE_URI не задан. Пропиши в .env строку вида "
        "postgresql+psycopg://user:pass@localhost:5432/forum_statistic"
    )

echo = LOG_LEVEL == "DEBUG"

# СОЗНАТЕЛЬНО простой движок под краулер: одна сессия за раз, батч-запись.
# Async и большой пул из ботов тут не нужны (Kaiji 10/10 — на сотни юзеров).
# expire_on_commit=False — после commit() объекты не протухают (не дёргаем БД
# заново на каждый доступ к атрибуту). autoflush=False — сами решаем, когда flush,
# чтобы батч из сотен постов улетал одним разом, а не по строке.
try:
    engine = create_engine(
        DATABASE_URI,
        echo=echo,
        pool_pre_ping=True,   # revalidate коннект перед выдачей (долгий прогон рвёт idle)
        pool_recycle=1800,    # сам пересоздаёт коннект раз в 30 мин
        connect_args={
            # видно в pg_stat_activity вместо пустого application_name — чтобы
            # при разборе локов сразу понимать, чей это бэкенд.
            "application_name": "forum_statistic_crawler",
            # Серверные таймауты (мс), ставятся на КАЖДЫЙ коннект.
            #  - idle_in_transaction_session_timeout=60с — ровно то, что прибило бы
            #    зомби, повесившего базу: Postgres САМ закроет транзакцию, висящую
            #    'idle in transaction' дольше минуты (напр. процесс завис в Python).
            #  - lock_timeout=10с — не ждать чужой лок вечно, а упасть с ошибкой.
            # statement_timeout СОЗНАТЕЛЬНО не ставим: resolve.py гонит большие
            # UPDATE по всей таблице постов (до 1.6М строк) — он может законно
            # длиться дольше любого «разумного» лимита, глобальный кап его убьёт.
            "options": (
                "-c idle_in_transaction_session_timeout=60000 "
                "-c lock_timeout=10000"
            ),
        },
    )
    SessionLocal = sessionmaker(bind=engine, expire_on_commit=False, autoflush=False)
    logger.info(f"Postgres engine ready: {engine.url.host}/{engine.url.database}")
except Exception as e:
    logger.error(f"Error when trying to create engine: {e}")
    raise

Base = declarative_base()
