import constants
from database.uow import UnitOfWork


async def unembedded_rows(db, session_local) -> list:
    async with UnitOfWork(session_local) as uow:
        return await db.get_unembedded(uow.session, constants.EMBED_DB_BATCH)
