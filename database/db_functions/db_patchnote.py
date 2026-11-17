
from datetime import datetime, timezone, timedelta

from sqlalchemy import select, update, delete, func

import constants
from database.models.PatchNotes import PatchNote
from database.models.PatchBlocks import PatchBlock
from database.models.Updates import Update
from helpers.logger import internal_logger as logger



_FREE = (
    Update.our_tag == constants.PATCH_TAG,
    Update.status.is_not(True),
    Update.took_at.is_(None),
    func.coalesce(Update.retries, 0) < constants.MAX_UPDATE_RETRIES,
)





async def get_topic(session, lang="ru"):
    logger.debug("Called function")
    stmt = (select(Update.id, Update.title, Update.text, Update.images)
            .where(*_FREE, Update.lang == lang)
            .order_by(Update.id)
            .limit(1)
            .with_for_update(skip_locked=True))
    return (await session.execute(stmt)).first()



async def get_bugged_updates(session, timer):
    logger.debug("Called function")
    cutoff = datetime.now(timezone.utc) - timedelta(minutes=timer)
    rows = (await session.execute(
        select(Update.id)
        .where(Update.status.is_not(True),
               Update.took_at.is_not(None),
               Update.took_at < cutoff)
        .order_by(Update.id)
        .with_for_update(skip_locked=True)
    )).all()
    return rows


async def update_topic(session, note_id):
    logger.debug("Called function")
    result = await session.execute(
        update(Update)
        .where(Update.id == note_id)
        .values(took_at=datetime.now(timezone.utc))
    )
    return result.rowcount


async def successful_patchnote(session, note_id, blocks, notes):
    logger.debug("Called function")
    await session.execute(delete(PatchNote).where(PatchNote.update_id == note_id))
    await session.execute(delete(PatchBlock).where(PatchBlock.update_id == note_id))

    block_rows = [
        {"update_id": note_id, "source": block["source"], "source_id": block["source_id"],
         "verdict": block["verdict"], "note": block["note"], "body": block["body"]}
        for block in blocks
    ]
    if block_rows:
        await session.execute(PatchBlock.__table__.insert(), block_rows)

    note_rows = [
        {"update_id": note_id, "num": num, "source": note["source"],
         "source_id": note["source_id"], "proof": note["proof"], "type": note["type"],
         "scope": note["scope"], "change": note["change"], "patchnote": note["text"],
         "flag": note["flag"]}
        for num, note in enumerate(notes, start=1)
    ]
    if note_rows:
        await session.execute(PatchNote.__table__.insert(), note_rows)

    await session.execute(
        update(Update)
        .where(Update.id == note_id)
        .values(status=True)
    )
    return len(note_rows)


async def failed_patchnote(session, note_id):
    logger.debug("Called function")
    await session.execute(
        update(Update)
        .where(Update.id == note_id)
        .values(status=False, took_at=None, retries=func.coalesce(Update.retries, 0) + 1)
    )


async def release_patchnote(session, note_id):
    logger.debug("Called function")
    result = await session.execute(
        update(Update)
        .where(Update.id == note_id)
        .values(status=None, took_at=None)
    )
    return result.rowcount


async def get_unembedded(session, limit):
    logger.debug("Called function")
    stmt = (select(PatchNote.id, PatchNote.patchnote)
            .where(PatchNote.embedding.is_(None))
            .order_by(PatchNote.id)
            .limit(limit))
    return (await session.execute(stmt)).all()


async def set_embeddings(session, rows):
    logger.debug("Called function")
    await session.execute(update(PatchNote), rows)
    return len(rows)

async def get_patchnote_data(session, limit, until, lang="ru"):
    result = (
        await session.execute
            (
            select(PatchNote.id, PatchNote.proof, PatchNote.change, PatchNote.scope, PatchNote.patchnote, PatchNote.embedding, Update.published_at)
            .join(Update, PatchNote.update_id == Update.id)
            .where(PatchNote.checked==False, Update.published_at < until, Update.lang == lang)
            .order_by(PatchNote.id)
            .limit(limit)
                )
            )
    return result.all()


async def mark_patchnotes_checked(session, ids):
    await session.execute(
        update(PatchNote)
        .where(PatchNote.id.in_(ids))
        .values(checked=True)
    )


async def get_patchnotes_for_late_matching(session, after, lang="ru"):
    stmt = (
        select(PatchNote.id, PatchNote.proof, PatchNote.change, PatchNote.scope,
               PatchNote.patchnote, PatchNote.embedding, PatchNote.qwen_embedding,
               Update.published_at)
        .join(Update, PatchNote.update_id == Update.id)
        .where(Update.published_at > after, Update.lang == lang)
        .order_by(PatchNote.id)
    )
    return (await session.execute(stmt)).all()
