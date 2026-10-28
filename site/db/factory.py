from sqlalchemy.ext.asyncio import create_async_engine, async_sessionmaker, AsyncSession

from config import get_settings

engine = create_async_engine(
    get_settings().database_uri,
    # the server has one core and ~1 GB of RAM: every spare connection is an idle
    # Postgres backend holding ~8 MB, and more of them than the core can serve
    # speeds nothing up
    pool_size=5,
    max_overflow=5,
    pool_pre_ping=True,
    pool_recycle=1800,
)

SessionLocal = async_sessionmaker(
    bind=engine,
    expire_on_commit=False,
    class_=AsyncSession,
)
