"""Persistence for Qwen vectors; existing embedding columns belong to FRIDA."""

from sqlalchemy import select, update, bindparam

from database.models import Topic
from database.models.Suggestions import Suggestion
from database.models.PatchNotes import PatchNote
from database.models.SuggestionTranslations import SuggestionTranslation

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
    vector = Suggestion.qwen_embedding_i8 if model is Suggestion else model.qwen_embedding
    return (await session.execute(
        select(model.id, vector.label("qwen_embedding")).where(model.id.in_(ids))
    )).all()

async def get_ru_to_en_unembedded(session, limit):
    stmt = (select(SuggestionTranslation.id, SuggestionTranslation.text)
            .where(SuggestionTranslation.qwen_embedding_en.is_(None))
            .order_by(SuggestionTranslation.id)
            .limit(limit))
    result = await session.execute(stmt)
    return result.all()


async def set_ru_to_en_embedding(session, rows):
    if rows:
        await session.execute(update(SuggestionTranslation), rows)
