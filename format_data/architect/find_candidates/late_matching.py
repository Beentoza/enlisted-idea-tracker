import numpy as np
from sklearn.feature_extraction.text import TfidfVectorizer

from database.db_functions import db_candidates, db_patchnote, db_suggestion
from database.uow import UnitOfWork
from format_data.architect.find_candidates import scoring, reverse_settings as settings
from format_data.architect.find_candidates.reverse_retrieval import normalized, top_indices
from helpers.logger import internal_logger as logger


class PatchnoteIndex:
    def __init__(self, changes):
        self.changes = changes
        self.frida = normalized([row.embedding for row in changes])
        self.qwen = normalized([row.qwen_embedding for row in changes])
        texts = [scoring.words(f"{row.proof} {row.change} {row.scope or ''}") for row in changes]
        self.vectorizer = TfidfVectorizer(
            sublinear_tf=True, ngram_range=(1, 2),
            token_pattern=r"(?u)\b\w+\b", dtype=np.float32,
        )
        self.lexical = self.vectorizer.fit_transform(texts) if any(texts) else None

    def retrieve(self, ideas):
        frida = normalized([row.embedding for row in ideas]) @ self.frida.T
        qwen = normalized([row.qwen_embedding for row in ideas]) @ self.qwen.T
        lexical = None
        if self.lexical is not None:
            lexical = (self.vectorizer.transform(
                [scoring.words(row.suggestion) for row in ideas],
            ) @ self.lexical.T).toarray()
        pools = []
        for i, idea in enumerate(ideas):
            eligible = np.array([
                change.published_at > idea.created_at for change in self.changes
            ], dtype=bool)
            channels = [top_indices(frida[i], eligible, settings.LATE_TOP_K),
                        top_indices(qwen[i], eligible, settings.LATE_TOP_K)]
            if lexical is not None:
                channels.append(top_indices(lexical[i], eligible, settings.LATE_TOP_K, positive_only=True))
            pools.append(list(dict.fromkeys(int(j) for channel in channels for j in channel)))
        return pools


def pick_candidates(ideas, changes, pools, model):
    candidates = []
    for idea, pool in zip(ideas, pools):
        if not pool:
            continue
        scores = np.asarray(scoring.rerank(
            model, idea.suggestion, [changes[i] for i in pool],
        )).reshape(-1)
        if len(scores) != len(pool) or not np.isfinite(scores).all():
            raise ValueError("BGE returned invalid scores")
        candidates.extend(
            {"suggestion_id": idea.id, "patchnote_id": changes[i].id}
            for i, score in zip(pool, scores) if score >= settings.BGE_MIN_SCORE
        )
    return candidates


async def save_candidates(ideas, candidates, *, session_local):
    async with UnitOfWork(session_local) as uow:
        await db_candidates.add_candidates(uow.session, candidates)
        await db_suggestion.mark_late_suggestions_checked(
            uow.session, [row.id for row in ideas],
        )


async def run(*, session_local, lang="ru"):
    async with UnitOfWork(session_local) as uow:
        await uow.session.connection(
            execution_options={"isolation_level": "REPEATABLE READ"},
        )
        ideas = await db_suggestion.get_late_suggestions_for_matching(uow.session, lang=lang)
        if not ideas:
            return
        changes = await db_patchnote.get_patchnotes_for_late_matching(
            uow.session, min(row.created_at for row in ideas), lang=lang,
        )
    if any(row.embedding is None or row.qwen_embedding is None for row in changes):
        logger.warning("Late matching postponed: missing FRIDA or Qwen vectors in changes")
        return
    index = PatchnoteIndex(changes) if changes else None
    model = None
    for start in range(0, len(ideas), settings.CHANGE_BATCH):
        batch = ideas[start:start + settings.CHANGE_BATCH]
        pools = index.retrieve(batch) if index is not None else [[] for _ in batch]
        if model is None and any(pools):
            model = scoring.load_reranker()
        candidates = pick_candidates(batch, changes, pools, model)
        await save_candidates(batch, candidates, session_local=session_local)
        logger.info(f"Late matching: {len(batch)} ideas, {sum(map(len, pools))} retrieved pairs, "
                    f"{len(candidates)} passing BGE")
