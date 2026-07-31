import asyncio


from database.uow import UnitOfWork
from database.db_functions import db_authormonth
from helpers.logger import internal_logger as logger


def add_values(topic, monthly_cells, tokens_input, tokens_output):
    monthly_cells.append(topic)
    tokens_input +=  topic.tokens_input
    tokens_output += topic.tokens_output
    return monthly_cells, tokens_input, tokens_output

def gemini_first_cell(model: list):
    model_tokens_input, model_tokens_output, model = model
    with UnitOfWork() as uow:
        flag = True
        monthly_cells = []
        tokens_input, tokens_output = 0, 0
        starter_topic = db_authormonth.get_initial_giant(uow.session)

        if starter_topic is not None:
            db_authormonth.update_cell(uow.session, starter_topic.id, model)
            monthly_cells, tokens_input, tokens_output = add_values(starter_topic, monthly_cells, tokens_input, tokens_output)

            while flag:
                topic = db_authormonth.get_remains_cell_for_gemini(uow.session, model_tokens_input-tokens_input, model_tokens_output-tokens_output)

                if topic is None:
                    logger.success(f"got batch of {len(monthly_cells)} cells, {tokens_input} in / {tokens_output} out tokens")
                    return monthly_cells
                else:
                    db_authormonth.update_cell(uow.session, topic.id, model)
                    monthly_cells, tokens_input, tokens_output = add_values(topic, monthly_cells, tokens_input,
                                                                            tokens_output)


    return monthly_cells

def gemini_second_cell(model):
    model_tokens_input, model_tokens_output, model = model
    with UnitOfWork() as uow:
        flag = True
        monthly_cells = []
        tokens_input, tokens_output = 0, 0
        starter_topic = db_authormonth.get_small_for_gemini(uow.session)
        if starter_topic is not None:
            db_authormonth.update_cell(uow.session, starter_topic.id, model)
            monthly_cells, tokens_input, tokens_output = add_values(starter_topic, monthly_cells, tokens_input, tokens_output)
            while flag:
                topic = db_authormonth.get_remains_cell_for_gemini(uow.session, model_tokens_input-tokens_input, model_tokens_output-tokens_output)
                if topic is None:
                    logger.success('3')
                    return monthly_cells
                else:
                    db_authormonth.update_cell(uow.session, topic.id, model)
                    monthly_cells, tokens_input, tokens_output = add_values(topic, monthly_cells, tokens_input,
                                                                            tokens_output)
        else:
            logger.success('2')
            return monthly_cells


def gemma_cell(model):
    model_tokens_input, model_tokens_output, model = model
    with UnitOfWork() as uow:
        flag = True
        monthly_cells = []
        tokens_input, tokens_output = 0, 0
        starter_topic = db_authormonth.get_small_for_gemma(uow.session)
        if starter_topic is not None:
            db_authormonth.update_cell(uow.session, starter_topic.id, model)
            monthly_cells, tokens_input, tokens_output = add_values(starter_topic, monthly_cells, tokens_input, tokens_output)
            while flag:
                topic = db_authormonth.get_remains_cell_for_gemma(uow.session, model_tokens_input-tokens_input, model_tokens_output-tokens_output)
                if topic is None:
                    logger.success('3')
                    return monthly_cells
                else:
                    db_authormonth.update_cell(uow.session, topic.id, model)
                    monthly_cells, tokens_input, tokens_output = add_values(topic, monthly_cells, tokens_input,
                                                                            tokens_output)
        else:
            return None


