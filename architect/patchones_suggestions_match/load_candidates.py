import json
from pathlib import Path

from sqlalchemy import update

from database.models.Suggestions import Suggestion
from database.uow import UnitOfWork
from helpers.logger import internal_logger as logger

PROBE = Path(__file__).resolve().parent.parent.parent / "architect_probe"
SRC = PROBE / "judge_tasks_all.jsonl"
SHARDS = PROBE / "shards"


def _tasks():
    if SRC.exists():
        with SRC.open(encoding="utf-8") as fh:
            for line in fh:
                if line.strip():
                    yield json.loads(line)
        return
    for shard in sorted(SHARDS.glob("judge_tasks_all_*.json")):
        yield from json.loads(shard.read_text(encoding="utf-8"))


def load_candidates():
    rows = [(t["topic_id"], t["num"], [int(c["id"]) for c in t["cand"]]) for t in _tasks()]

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
