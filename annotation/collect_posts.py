from database.db_functions import db_post
from database.uow import  UnitOfWork
from helpers.logger import internal_logger as logger


def posts_by_part(part_id):
    with UnitOfWork() as uow:
        rows = db_post.get_posts_by_part(uow.session, part_id)
        logger.debug(f"Got {len(rows)} posts for part {part_id}")
        return rows


def batch_posts_by_parts(parts):
    logger.info(f"Started getting posts for {len(parts)} parts")
    payload = []
    for part in parts:
        post_rows = posts_by_part(part.id)
        if not post_rows:
            logger.warning(f"part {part.id} (cell {part.author_month_id}, "
                           f"part {part.part_no}) has no posts, "
                           f"not sending it")
            continue
        payload.append({
            "cell_id": part.id,
            "posts": [{"post_id": pid, "text": text} for pid, text in post_rows],
        })
        if len(post_rows) != part.post_count:
            logger.warning(f"part {part.id}: {len(post_rows)} posts by part_id, "
                           f"{part.post_count} in author_part.post_count")

    logger.info(f"Got posts for {len(payload)} parts")
    return payload

