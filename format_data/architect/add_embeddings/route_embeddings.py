from database.uow import UnitOfWork


def save_embeddings(db, ids: list[int], vectors) -> int:
    rows = [{"id": row_id, "embedding": vector.tolist()}
            for row_id, vector in zip(ids, vectors)]
    with UnitOfWork() as uow:
        return db.set_embeddings(uow.session, rows)
