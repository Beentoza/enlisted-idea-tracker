import time

import constants
from database.factory import create_session_factory
from database.uow import UnitOfWork
from database.db_functions import db_candidates
from format_data.architect.score_pairs.request_scores import load_model, score, doc_text
from helpers.logger import internal_logger as logger


def get_pairs(*, session_local):
    with UnitOfWork(session_local) as uow:
        return db_candidates.get_unscored(uow.session, constants.SCORE_DB_BATCH)


def save_scores(pair_rows, scores, *, session_local):
    rows = [{"id": row.id, "ce_score": s} for row, s in zip(pair_rows, scores)]
    with UnitOfWork(session_local) as uow:
        return db_candidates.set_scores(uow.session, rows)


def main():
    engine, session_local = create_session_factory(
        constants.SYNC_POOL_SIZE, constants.SYNC_MAX_OVERFLOW, constants.SYNC_POOL_TIMEOUT,
    )
    try:
        model, tok = load_model()
        done = 0
        t0 = time.perf_counter()
        while True:
            pair_rows = get_pairs(session_local=session_local)
            if not pair_rows:
                break

            scores = score(model, tok, [(row.suggestion, doc_text(row.patchnote, row.proof)) for row in pair_rows])
            done += save_scores(pair_rows, scores, session_local=session_local)
            logger.info(f"suggestion_candidate: {done} scored, {done / (time.perf_counter() - t0):.1f} pairs/s")

        logger.success(f"suggestion_candidate: done, {done} pairs in {time.perf_counter() - t0:.1f} s")
    finally:
        engine.dispose()


if __name__ == "__main__":
    main()
