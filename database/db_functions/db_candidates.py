from sqlalchemy import select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import aliased

from helpers.logger import internal_logger as logger
from database.models.SuggestionCandidates import SuggestionCandidate
from database.models.SuggestionSimilarCandidates import SuggestionSimilarCandidate
from database.models.Suggestions import Suggestion
from database.models.PatchNotes import PatchNote

"""IDEA-CHANGE FUNCTIONS"""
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

"""IDEA-IDEA FUNCTIONS"""

def add_similar_candidates(session, rows):
    logger.debug("Called function")

    block_rows = [
        {"suggestion_id": row['suggestion_id'], "candidate_id": row["candidate_id"]}
        for row in rows
    ]
    if block_rows:
        stmt = insert(SuggestionSimilarCandidate.__table__).on_conflict_do_nothing(
            constraint="uq_suggestion_similar_candidates_pair",
        )
        session.execute(stmt, block_rows)


def get_similar_unscored(session, limit):
    logger.debug("Called function")
    source = aliased(Suggestion)
    candidate = aliased(Suggestion)
    stmt = (select(
        SuggestionSimilarCandidate.id,
      SuggestionSimilarCandidate.suggestion_id, SuggestionSimilarCandidate.candidate_id,
        source.suggestion, candidate.suggestion)
        .join(source, SuggestionSimilarCandidate.suggestion_id==source.id)
        .join(candidate, SuggestionSimilarCandidate.candidate_id==candidate.id)
            .where(SuggestionSimilarCandidate.ce_score.is_(None))
        .order_by(SuggestionSimilarCandidate.id)
        .limit(limit)
    )
    result = session.execute(stmt)
    return result.all()


def set_similar_scores(session, rows):
    logger.debug("Called function")
    session.execute(update(SuggestionSimilarCandidate), rows)
    return len(rows)