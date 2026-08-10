from database.db_functions import db_authorpart, db_post_tag
from database.uow import UnitOfWork
from helpers.logger import internal_logger as logger
from sqlalchemy.orm import Session


def mark_failed_parts(payload: list[dict]) -> None:
    """Marking cell as failed"""
    with UnitOfWork() as uow:
        for cell in payload:
            db_authorpart.part_failed_status(uow.session, cell["cell_id"])
    logger.info(f"marked {len(payload)} parts failed")


def route_parts(ok: list[dict], partial: list[dict], bad: list[dict]) -> None:
    with UnitOfWork() as uow:
        for got in ok:
            db_authorpart.part_success_status(
                uow.session, got["cell_id"], got.get("summary"), got.get("themes"))
            _write_tags(uow.session, got)
        for got in partial:
            _write_tags(uow.session, got)
            db_authorpart.part_failed_status(uow.session, got["cell_id"])
        for cell in bad:
            db_authorpart.part_failed_status(uow.session, cell["cell_id"])


def _write_tags(session: Session, got: dict) -> None:
    """Adding into DB theme, fit and tone for post"""
    part_id = got["cell_id"]
    stray = 0
    for post in got["posts"]:
        rows = db_post_tag.update_post_tag_in_part(
            session, part_id, post["post_id"], post["tone"],
            post.get("theme"), post.get("fit"))
        if rows == 0:
            stray += 1
    if stray:
        logger.warning(f"part {part_id}: {stray} posts don't belong to this part, "
                       f"their tags were NOT written")


