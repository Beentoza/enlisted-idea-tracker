import constants
from database.uow import UnitOfWork


def unembedded_rows(db, session_local) -> list:
    with UnitOfWork(session_local) as uow:
        return db.get_unembedded(uow.session, constants.EMBED_DB_BATCH)
