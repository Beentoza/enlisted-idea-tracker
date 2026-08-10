import constants
from database.uow import UnitOfWork
from database.db_functions import db_authorpart
from helpers.logger import internal_logger as logger


def llm_giant_part(model):
    """For LLM getting cells, while count under constants.SLM_CELLS_PER_REQUEST and there's cells which going inside
    tokens_input and tokens_output limit. Updating cells inside DB, adding model and created_at. First
    cell is selected by input tokens desc.
    """
    budget_input, budget_output, model_name = model
    with UnitOfWork() as uow:
        parts = []
        tokens_input, tokens_output = 0, 0

        seed = db_authorpart.get_initial_giant_part(uow.session)
        if seed is None:
            return parts
        db_authorpart.update_part(uow.session, seed.id, model_name)
        parts.append(seed)
        tokens_input += seed.tokens_input
        tokens_output += seed.tokens_output

        while len(parts) < constants.LLM_CELLS_PER_REQUEST:
            part = db_authorpart.get_remains_part_for_llm(
                uow.session,
                budget_input - tokens_input,
                budget_output - tokens_output)
            if part is None:
                break
            db_authorpart.update_part(uow.session, part.id, model_name)
            parts.append(part)
            tokens_input += part.tokens_input
            tokens_output += part.tokens_output

        logger.success(f"{model_name}: collected {len(parts)} parts at "
                       f"K={constants.LLM_CELLS_PER_REQUEST}, "
                       f"{tokens_input} in / {tokens_output} out")
        return parts


def llm_part(model):
    """For LLM getting cells, while count under constants.SLM_CELLS_PER_REQUEST and there's cells which going inside
    tokens_input and tokens_output limit. Updating cells inside DB, adding model and created_at"""
    budget_input, budget_output, model_name = model
    with UnitOfWork() as uow:
        parts = []
        tokens_input, tokens_output = 0, 0

        seed = db_authorpart.get_small_for_llm_part(uow.session)
        if seed is None:
            return parts
        db_authorpart.update_part(uow.session, seed.id, model_name)
        parts.append(seed)
        tokens_input += seed.tokens_input
        tokens_output += seed.tokens_output

        while len(parts) < constants.LLM_CELLS_PER_REQUEST:
            part = db_authorpart.get_remains_part_for_llm(
                uow.session,
                budget_input - tokens_input,
                budget_output - tokens_output)
            if part is None:
                break
            db_authorpart.update_part(uow.session, part.id, model_name)
            parts.append(part)
            tokens_input += part.tokens_input
            tokens_output += part.tokens_output

        logger.success(f"{model_name}: collected {len(parts)} parts at "
                       f"K={constants.LLM_CELLS_PER_REQUEST}, "
                       f"{tokens_input} in / {tokens_output} out")
    return parts


def slm_part(model):
    """For SLM getting cells, while count under constants.SLM_CELLS_PER_REQUEST and there's cells which going inside
    tokens_input and tokens_output limit. Updating cells inside DB, adding model and created_at"""
    budget_input, budget_output, model_name = model
    with UnitOfWork() as uow:
        parts = []
        tokens_input, tokens_output = 0, 0

        seed = db_authorpart.get_small_for_slm_part(uow.session)
        if seed is None:
            return parts
        db_authorpart.update_part(uow.session, seed.id, model_name)
        parts.append(seed)
        tokens_input += seed.tokens_input
        tokens_output += seed.tokens_output

        while len(parts) < constants.SLM_CELLS_PER_REQUEST:
            part = db_authorpart.get_remains_part_for_slm(
                uow.session,
                budget_input - tokens_input,
                budget_output - tokens_output)
            if part is None:
                break
            db_authorpart.update_part(uow.session, part.id, model_name)
            parts.append(part)
            tokens_input += part.tokens_input
            tokens_output += part.tokens_output

        logger.success(f"{model_name}: collected {len(parts)} parts at "
                       f"K={constants.SLM_CELLS_PER_REQUEST}, "
                       f"{tokens_input} in / {tokens_output} out")
        return parts
