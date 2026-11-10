import constants
from helpers import AI_requests
from format_data.architect.separate_suggestions.AI_request import Cut, SYSTEM_INSTRUCTION


def cut(text, tokens_input):
    return AI_requests.LLM_request(
        text,
        prompt=SYSTEM_INSTRUCTION,
        schema=Cut,
        timeout_ms=constants.CUT_REQUEST_TIMEOUT_MS,
        max_output_tokens=constants.CUT_FLASH_TOKENS_OUTPUT,
        stream=True,
        prompt_tokens=constants.CUT_PROMPT_TOKENS,
        tokens_input=tokens_input,
        tpm_input=constants.CUT_FLASH_TPM_INPUT,
        rpm=constants.CUT_FLASH_RPM,
    )
