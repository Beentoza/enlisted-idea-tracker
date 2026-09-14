import json
from pathlib import Path

from sqlalchemy import update

from database.models.Suggestions import Suggestion
from database.uow import UnitOfWork
from helpers.logger import internal_logger as logger

SRC = Path(__file__).resolve().parent.parent.parent / "architect_probe" / "judge_tasks_all.jsonl"


def load_candidates():
    rows = []
    with SRC.open(encoding="utf-8") as fh:
        for line in fh:
            if not line.strip():
                continue
            t = json.loads(line)
            rows.append((t["topic_id"], t["num"], [int(c["id"]) for c in t["cand"]]))

    written = 0
    with UnitOfWork() as uow:
        for topic_id, num, cand_ids in rows:
            result = uow.session.execute(
                update(Suggestion)
                .where(Suggestion.topic_id == topic_id, Suggestion.num == num)
                .values(judge_candidate_ids=cand_ids)
            )
            written += result.rowcount

    logger.success(f"loaded candidates for {written} of {len(rows)} suggestions")


if __name__ == "__main__":
    load_candidates()
