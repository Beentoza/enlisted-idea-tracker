# The single owner of the transaction.
# Db functions called inside it only add/execute and raise; they never commit or roll back.
# One UoW = one session = one transaction, so open it per page, not per user,
# to avoid creating a huge number of sessions.

class UnitOfWork:
    def __init__(self, factory):
        self.factory = factory
    async def __aenter__(self):
        self.session = self.factory()
        try:
            await self.session.begin()
        except BaseException:
            await self.session.close()
            raise
        return self

    async def __aexit__(self, exc_type, exc_val, exc_tb):
        try:
            if exc_type:
                await self.session.rollback()
            else:
                try:
                    await self.session.commit()
                except BaseException:
                    await self.session.rollback()
                    raise
        finally:
            await self.session.close()
