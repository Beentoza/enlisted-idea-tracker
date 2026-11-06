"""Persistence for Qwen vectors; existing embedding columns belong to FRIDA."""

from sqlalchemy import select, update

from database.models.Suggestions import Suggestion
from database.models.PatchNotes import PatchNote


async def get_unembedded(session, model, limit):
    text_column = Suggestion.suggestion if model is Suggestion else PatchNote.patchnote
    return (await session.execute(
        select(model.id, text_column.label("text"))
        .where(model.qwen_embedding.is_(None))
        .order_by(model.id)
        .limit(limit)
    )).all()


async def set_embeddings(session, model, rows):
    # ORM bulk UPDATE by primary key; every row includes id.
    if rows:
        await session.execute(update(model), rows)


async def get_vectors(session, model, ids):
    return (await session.execute(
        select(model.id, model.qwen_embedding).where(model.id.in_(ids))
    )).all()
