import constants
from architect.add_embeddings.select_embeddings import unembedded_rows
from database.uow import UnitOfWork
from database.db_functions import db_suggestion, db_patchnote


def get_ideas():
    with UnitOfWork() as uow:
        patchnote_rows = db_patchnote.get_patchnote_data(uow.session)
    while True:
        with UnitOfWork() as uow:
            rows = db_suggestion.get_suggestions_data(uow.session, constants.EMBED_DB_BATCH)
        if not rows:
            break

        # функция по деланию чего-то там
        ids = [row.id for row in rows]
        with UnitOfWork() as uow:
            rows = db_suggestion.update_suggestions_check_time(uow.session, ids)