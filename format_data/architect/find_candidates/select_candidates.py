"""One new change -> earlier ideas; downstream Qwen reranker/judge stay separate."""
import argparse
import asyncio

import numpy as np

import constants
from format_data.architect.find_candidates import scoring, reverse_settings as settings, late_matching
from format_data.architect.find_candidates.reverse_retrieval import IdeaIndex
from database.db_functions import db_candidates, db_patchnote, db_suggestion, db_qwen_embeddings
from database.models.PatchNotes import PatchNote
from database.models.Suggestions import Suggestion
from database.factory import create_session_factory
from database.uow import UnitOfWork
from helpers.logger import internal_logger as logger


async def get_matching_boundary(*, session_local, lang="ru"):
    async with UnitOfWork(session_local) as uow:
        await uow.session.connection(
            execution_options={"isolation_level": "REPEATABLE READ"},
        )
        return await db_suggestion.get_last_data_checked_suggestion(uow.session, lang=lang)


async def get_patchnotes(until, *, session_local, lang="ru"):
    async with UnitOfWork(session_local) as uow:
        return await db_patchnote.get_patchnote_data(
            uow.session, settings.CHANGE_BATCH, until, lang=lang,
        )


async def get_ideas(until, *, session_local, lang="ru"):
    async with UnitOfWork(session_local) as uow:
        return await db_suggestion.get_suggestions_for_matching(uow.session, until, lang=lang)


async def qwen_vectors(model, rows, *, session_local):
    by_id = {}
    for start in range(0, len(rows), 512):
        async with UnitOfWork(session_local) as uow:
            values = await db_qwen_embeddings.get_vectors(
                uow.session, model, [row.id for row in rows[start:start + 512]],
            )
        by_id.update({row.id: row.qwen_embedding for row in values})
    missing = [row.id for row in rows if by_id.get(row.id) is None]
    if missing:
        raise RuntimeError(
            f"{model.__tablename__}: missing Qwen vectors for {len(missing)} rows. "
            "Run python -m architect.add_embeddings.qwen first."
        )
    return [by_id[row.id] for row in rows]


def pick_candidates(ideas, changes, pools, model):
    result = []
    for change, pool in zip(changes, pools):
        pairs = [(ideas[i].suggestion, f"{change.patchnote} ({change.proof})") for i in pool]
        if not pairs:
            continue
        scores = model.predict(
            pairs, batch_size=constants.CAND_RERANK_GPU_BATCH, show_progress_bar=False,
        )
        scores = np.asarray(scores).reshape(-1)
        if len(scores) != len(pool) or not np.isfinite(scores).all():
            raise ValueError("BGE returned invalid scores")
        # Keep every passing pair, not the old per-idea top6 limit.
        result.extend(
            {"suggestion_id": ideas[i].id, "patchnote_id": change.id}
            for i, value in zip(pool, scores) if value >= settings.BGE_MIN_SCORE
        )
    return result


async def save_candidates(changes, candidates, *, session_local):
    # Empty candidate lists still complete a change. Both writes commit together.
    async with UnitOfWork(session_local) as uow:
        await db_candidates.add_candidates(uow.session, candidates)
        await db_patchnote.mark_patchnotes_checked(uow.session, [row.id for row in changes])


async def main(lang="ru"):
    # Keep one boundary for the entire run: the idea index is also built once.
    engine, session_local = create_session_factory(
        constants.SYNC_POOL_SIZE, constants.SYNC_MAX_OVERFLOW, constants.SYNC_POOL_TIMEOUT,
    )
    try:
        await late_matching.run(session_local=session_local, lang=lang)
        until = await get_matching_boundary(session_local=session_local, lang=lang)
        if until is None:
            logger.info("No suggestion topics; changes remain unchecked")
            return
        logger.info(f"Reverse matching boundary (exclusive): {until}")
        changes = await get_patchnotes(until, session_local=session_local, lang=lang)
        if not changes:
            logger.info("No unchecked changes before the matching boundary")
            return
        ideas = await get_ideas(until, session_local=session_local, lang=lang)
        if not ideas:
            # No prepared corpus is not evidence of zero matches; leave changes pending.
            logger.warning("No FRIDA-ready ideas; changes remain unchecked")
            return
        index = IdeaIndex(ideas, await qwen_vectors(Suggestion, ideas, session_local=session_local))
        model = None
        while changes:
            # Fail before any checked flags are written if preparation is incomplete.
            if any(row.embedding is None for row in changes):
                raise RuntimeError("Missing FRIDA vectors. Run architect.add_embeddings.main first.")
            pools = index.retrieve(changes, await qwen_vectors(PatchNote, changes, session_local=session_local), settings.TOP_K)
            if model is None and any(pools):
                model = scoring.load_reranker()
            candidates = pick_candidates(ideas, changes, pools, model)
            await save_candidates(changes, candidates, session_local=session_local)
            logger.info(f"Reverse: {len(changes)} changes, {sum(map(len, pools))} retrieved pairs, "
                        f"{len(candidates)} passing BGE")
            changes = await get_patchnotes(until, session_local=session_local, lang=lang)
    finally:
        await engine.dispose()


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--lang", choices=("ru", "en"), default="ru")
    asyncio.run(main(parser.parse_args().lang))
