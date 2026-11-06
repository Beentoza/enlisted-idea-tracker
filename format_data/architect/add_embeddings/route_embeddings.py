from database.uow import UnitOfWork


def save_embeddings(db, ids: list[int], vectors, session_local) -> int:
    rows = [{"id": row_id, "embedding": vector.tolist()}
            for row_id, vector in zip(ids, vectors)]
    with UnitOfWork(session_local) as uow:
        return db.set_embeddings(uow.session, rows)
