import constants
from helpers import AI_requests
from format_data.separate_suggestions.AI_request import Cut, SYSTEM_INSTRUCTIONS, PROMPT_TOKENS_BY_FORUM


def cut(text, tokens_input, *, forum="ru"):
    return AI_requests.LLM_request(
        text,
        prompt=SYSTEM_INSTRUCTIONS[forum],
        schema=Cut,
        timeout_ms=constants.CUT_REQUEST_TIMEOUT_MS,
        max_output_tokens=constants.CUT_FLASH_TOKENS_OUTPUT,
        stream=True,
        prompt_tokens=PROMPT_TOKENS_BY_FORUM[forum],
        tokens_input=tokens_input,
        tpm_input=constants.CUT_FLASH_TPM_INPUT,
        rpm=constants.CUT_FLASH_RPM,
    )
