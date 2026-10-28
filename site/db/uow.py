from types import TracebackType

from sqlalchemy.ext.asyncio import AsyncSession

from db.factory import SessionLocal


class UnitOfWork:
    session: AsyncSession

    async def __aenter__(self) -> "UnitOfWork":
        """Open a new session and start a transaction"""
        self.session = SessionLocal()
        await self.session.begin()
        return self

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        """Commit on success, rollback on exception, then always close the session"""
        try:
            if exc_type is None:
                await self.session.commit()
            else:
                await self.session.rollback()
        finally:
            await self.session.close()
