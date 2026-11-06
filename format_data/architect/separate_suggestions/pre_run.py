import constants
from database.uow import UnitOfWork
from database.db_functions import db_suggestion
from helpers.logger import internal_logger as logger
from get_data.forum.post_parse import marked_cooked


def _budget(topic_id, title, cooked, text_clean):
    text, images = marked_cooked(cooked)
    tokens_input = round((len(title) + len(text or "")) / constants.CHARS_PER_TOKEN) \
        + constants.CUT_TOKENS_PER_IMAGE * len(images)
    tokens_output = round(constants.CUT_OUTPUT_BASE + constants.CUT_OUTPUT_PER_CHAR * len(text_clean or ""))
    return {"topic_id": topic_id, "cut_tokens_input": tokens_input, "cut_tokens_output": tokens_output}


def pre_run():
    with UnitOfWork() as uow:
        rows = [_budget(*row) for row in db_suggestion.get_topics_without_budget(uow.session)]
        db_suggestion.set_cut_budgets(uow.session, rows)
    logger.info(f"topics.cut_tokens: {len(rows)} rows")
    logger.success("pre_run done")


if __name__ == "__main__":
    pre_run()
