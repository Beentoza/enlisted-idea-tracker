import constants
from database.uow import UnitOfWork


def unembedded_rows(db) -> list:
    with UnitOfWork() as uow:
        return db.get_unembedded(uow.session, constants.EMBED_DB_BATCH)
