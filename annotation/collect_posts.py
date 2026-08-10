from database.db_functions import db_post_tag
from database.uow import  UnitOfWork
from helpers.logger import internal_logger as logger


def get_data(date):
    if date.month == 12:
        next_month = date.replace(year=date.year + 1, month=1)
    else:
        next_month = date.replace(month=date.month + 1)

    return next_month


def posts_by_author_month(author_id, date):
    with UnitOfWork() as uow:
        next_month = get_data(date)
        rows = db_post_tag.get_all_topics_by_period(uow.session, author_id, date, next_month)
        logger.debug(f"Got posts for {author_id} within {date}")
        return rows

def  batch_posts_by_author_months(data):
    logger.info(f'Started getting posts for {data} author months')
    cells = []
    for table_id, author_id, date, _, _ in data:


        cell = {"cell_id": table_id, "posts": []}
        post_rows = posts_by_author_month(author_id, date)

        for post_id, text in post_rows:
            cell["posts"].append({"post_id": post_id, "text": text})
        cells.append(cell)
        logger.debug(f"Author {author_id}, got {len(post_rows)}")

    logger.info(f"Got posts for {len(cells)} batches")
    return cells


def posts_by_part(part_id):
    with UnitOfWork() as uow:
        rows = db_post_tag.get_posts_by_part(uow.session, part_id)
        logger.debug(f"Got {len(rows)} posts for part {part_id}")
        return rows


def batch_posts_by_parts(parts):
    logger.info(f"Started getting posts for {len(parts)} parts")
    payload = []
    for part in parts:
        post_rows = posts_by_part(part.id)
        if not post_rows:
            logger.warning(f"part {part.id} (cell {part.author_month_id}, "
                           f"part {part.part_no}/{part.part_total}) has no posts, "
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

