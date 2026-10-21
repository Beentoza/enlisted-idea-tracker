import numpy as np

import constants
from architect.add_embeddings.select_embeddings import unembedded_rows
from database.uow import UnitOfWork
from database.db_functions import db_suggestion, db_patchnote, db_candidates
from architect.find_candidates import scoring

def get_patchnotes():
    with UnitOfWork() as uow:
        return db_patchnote.get_patchnote_data(uow.session)

def get_ideas():
    with UnitOfWork() as uow:
        return db_suggestion.get_suggestions_data(uow.session, constants.EMBED_DB_BATCH)

def save_candidates(idea_rows, candidates):
    ids = [row.id for row in idea_rows]
    candidates = [
        {"suggestion_id": suggestion_id, "patchnote_id": patchnote_id, "ce_score": score}
        for suggestion_id, pairs in candidates
        for patchnote_id, score in pairs
    ]
    with UnitOfWork() as uow:
        db_suggestion.update_suggestions_check_time(uow.session, ids)
        db_candidates.add_candidates(uow.session, candidates)

def pick_candidates(idea_rows, patchnote_rows, word_index, pat_matrix, model):
    w = scoring.word_scores(word_index, [r.suggestion for r in idea_rows])
    e = scoring.emb_scores(pat_matrix, [r.embedding for r in idea_rows])
    result = []
    # ТВОЁ: в w и e выкинуть клетки, где правка вышла раньше отметки просьбы
    for i, row in enumerate(idea_rows):
        mask = np.array([patchnote_row.published_at > row.last_checked_at for patchnote_row in patchnote_rows])
        w[i][~mask] = e[i][~mask] = -np.inf
        a = np.argsort(-w[i], kind="stable")[:10]
        b = np.argsort(-e[i], kind="stable")[:10]
        a = [j for j in a if w[i][j] > 0]
        b = [j for j in b if e[i][j] > -np.inf]
        cand = list(dict.fromkeys( a + b))
        # ТВОЁ: номера 10 лучших правок по w[i] и 10 лучших по e[i], склеить без повторов → cand

        scores = scoring.rerank(model, row.suggestion, [patchnote_rows[j] for j in cand])  # готовая

        # ТВОЁ: отсортировать cand по scores, оставить 6, проверить порог 0.01, сложить в result
        best = sorted(zip(cand, scores), key=lambda p: p[1], reverse=True)[:constants.CAND_KEEP]
        if not best or best[0][1] < constants.CAND_MIN_CE:
            best = []
        result.append((row.id, [(patchnote_rows[j].id, score) for j, score in best]))

    return result

def get_patchnote_data(patchnote_rows):
    return scoring.fit_words(patchnote_rows), scoring.fit_embeddings(patchnote_rows)

def main():
    patchnote_rows = get_patchnotes()
    word_index, pat_matrix = get_patchnote_data(patchnote_rows)
    model = scoring.load_reranker()
    while True:
        idea_rows = get_ideas()
        if not idea_rows:
            break

        candidates = pick_candidates(idea_rows, patchnote_rows, word_index, pat_matrix, model)
        save_candidates(idea_rows, candidates)


if __name__ == "__main__":
    main()
