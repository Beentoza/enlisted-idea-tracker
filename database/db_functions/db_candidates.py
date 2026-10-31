from sqlalchemy import select, update
from sqlalchemy.dialects.postgresql import insert

from helpers.logger import internal_logger as logger
from database.models.SuggestionCandidates import SuggestionCandidate
from database.models.Suggestions import Suggestion
from database.models.PatchNotes import PatchNote


def add_candidates(session, rows):
    logger.debug("Called function")

    block_rows = [
        {"suggestion_id": row['suggestion_id'], "patchnote_id": row["patchnote_id"]}
        for row in rows
    ]
    if block_rows:
        # Existing forward-pass candidates keep their Qwen scores.
        stmt = insert(SuggestionCandidate.__table__).on_conflict_do_nothing(
            constraint="uq_suggestion_patchnote_candidates_pair"
        )
        session.execute(stmt, block_rows)


def get_unscored(session, limit):
    logger.debug("Called function")
    stmt = (select(SuggestionCandidate.id, Suggestion.suggestion, PatchNote.patchnote, PatchNote.proof)
            .join(Suggestion, SuggestionCandidate.suggestion_id == Suggestion.id)
            .join(PatchNote, SuggestionCandidate.patchnote_id == PatchNote.id)
            .where(SuggestionCandidate.ce_score.is_(None))
            .order_by(SuggestionCandidate.id)
            .limit(limit))
    return session.execute(stmt).all()


def set_scores(session, rows):
    logger.debug("Called function")
    session.execute(update(SuggestionCandidate), rows)
    return len(rows)
