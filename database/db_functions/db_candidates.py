from helpers.logger import internal_logger as logger
from database.models.SuggestionCandidates import SuggestionCandidate


def add_candidates(session, rows):
    logger.debug("Called function")

    block_rows = [
        {"suggestion_id": row['suggestion_id'], "patchnote_id": row["patchnote_id"], "ce_score": row["ce_score"]}
        for row in rows
    ]
    if block_rows:
        session.execute(SuggestionCandidate.__table__.insert(), block_rows)