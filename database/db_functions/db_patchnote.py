
from datetime import datetime, timezone, timedelta

from sqlalchemy import select, update, delete

import constants
from database.models.PatchNotes import PatchNote
from database.models.Updates import Update
from helpers.logger import internal_logger as logger



_FREE = (
    Update.status.is_not(True),
    Update.took_at.is_(None),
    Update.retries < constants.MAX_UPDATE_RETRIES,
)





def get_topic(session):
    logger.debug("Called function")
    stmt = (select(Update.news_id, Update.title, Update.text, Update.images)
            .where(*_FREE)
            .order_by(Update.news_id)
            .limit(1)
            .with_for_update(skip_locked=True))
    return session.execute(stmt).first()



def update_topic(session, note_id):
    logger.debug("Called function")
    result = session.execute(
        update(Update)
        .where(Update.news_id == note_id)
        .values(took_at=datetime.now(timezone.utc))
    )
    return result.rowcount


def successful_patchnote(session, note_id, notes):
    rows = [
            {"patchnote_topic_id": note_id, "num": num, "patchnote": patchnote, "anchor": anchor}
            for num, (patchnote, anchor) in enumerate(notes, start=1)
        ]
    if rows:
        session.execute(PatchNote.__table__.insert(), rows)

    session.execute(
        update(Update)
        .where(Update.news_id == note_id)
        .values(status=True)
    )
    return len(rows)


def failed_patchnote(session, note_id):

    session.execute(
        update(Update)
        .where(Update.news_id == note_id)
        .values(status=False, retries=Update.retries + 1)
    )



def release_patchnote(session, note_id):
    logger.debug("Called function")
    result = session.execute(
        update(Update)
        .where(Update.news_id == note_id)
        .values(status=None, took_at=None)
    )
    return result.rowcount