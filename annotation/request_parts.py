from annotation import LLM_requests
from helpers.logger import internal_logger as logger


def request_llm(payload: list[dict], llm_model: str, tokens_input: int = 0) -> str | None:
    """Request to AI"""
    response = LLM_requests.compress(
        LLM_requests.serialize(payload),
        llm_model=llm_model,
        timeout_ms=LLM_requests.request_timeout_ms(llm_model),
        tokens_input=tokens_input,
    )
    logger.info(f"Got response from {llm_model}")
    return response


def validate_llm_response(response: str | None, llm_model: str) -> list[dict] | bool:
    """Transforming AI answer into json: checking lost posts, lost cells, fit for posts and themes"""
    validated = LLM_requests.format_answer(response)
    if not validated:
        logger.warning(f"{llm_model} couldn't validate json")
        return False
    return validated