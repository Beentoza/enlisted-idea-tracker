import asyncio
import json
from pathlib import Path

from PIL.DdsImagePlugin import item
from pydantic import BaseModel, ConfigDict, ValidationError

from database.db_functions.db_suggestion import get_ru_to_en_suggestions, set_ru_to_en_translations
import constants
from database.factory import create_session_factory
from database.uow import UnitOfWork
from helpers import AI_requests
from helpers.logger import internal_logger as logger


TRANSLATION_PROMPT = (Path(__file__).resolve().parent / "translation_prompt_en.txt").read_text(encoding="utf-8")


class Translation(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    id: int
    suggestion: str


class TranslationAnswer(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    translations: list[Translation]


async def get_suggestions_batch(session_local, last_seen_id):
    """Fetch the next batch of untranslated Russian suggestions after last_seen_id."""
    async with UnitOfWork(session_local) as uow:
        rows = await get_ru_to_en_suggestions(uow.session, constants.AI_TRANSLATION_BATCH, last_seen_id)
        return [
            {"id": row.id,
             "suggestion": row.suggestion}
            for row in rows
        ]

def _request_translation(payload: str, temperature: float) -> str:
    """Send a JSON batch to NVIDIA NIM and return the raw response text."""
    return AI_requests.NIM_request(
        payload,
        prompt=TRANSLATION_PROMPT,
        schema=TranslationAnswer,
        timeout_sec=constants.NIM_REQUEST_TIMEOUT_SEC,
        max_output_tokens=constants.NIM_TOKENS_OUTPUT,
        temperature=temperature,
        retry_incomplete=False,
    )


def translate_suggestions(list_of_suggestions) -> list[dict] | None:
    """Translate a batch from Russian to English and return ID and suggestion pairs.

    Try at temperature 0.0, then at 0.5 if the first response fails validation
    or exceeds the output limit. Return None if both attempts fail, or an empty
    list if the input batch is empty.
    """
    if not list_of_suggestions:
        return []

    payload = json.dumps({"suggestions": list_of_suggestions}, ensure_ascii=False)
    for temperature in (0.0, 0.5):
        try:
            raw = _request_translation(payload, temperature)
        except AI_requests.AnswerTooLong:
            logger.warning(f"Translation at temperature {temperature} exceeded the model output limit")
            continue

        try:
            answer = TranslationAnswer.model_validate_json(raw)
            translated = [item.model_dump() for item in answer.translations]
            validate_suggestions(list_of_suggestions, translated)
        except ValidationError as exc:
            logger.warning(f"Invalid translation at temperature {temperature}: {exc.error_count()} schema errors")
        except ValueError as exc:
            logger.warning(f"Invalid translation at temperature {temperature}: {exc}")
        else:
            return translated

    return None


def validate_suggestions(a,b):
    """Check that the translations have the same IDs and contain nonblank text.

    Return True on success. Raise ValueError if the batch does not match.
    """
    if len(a) != len(b):
        raise ValueError(f"translated_suggestions has different length")
    a_sorted = sorted(a, key=lambda x: x["id"])
    try:
        b_sorted = sorted(b, key=lambda x: x["id"])
    except KeyError:
        raise ValueError("translated_suggestions does not have id")

    for i in range(len(a_sorted)):
        if 'suggestion' not in b_sorted[i]:
            raise ValueError(f"{a_sorted[i]['id']} does not have suggestion in translated_suggestions")
        if a_sorted[i]['id'] != b_sorted[i]['id']:
            print(a_sorted[i]['id'], 'has different id in translation')
            raise ValueError(f"{a_sorted[i]['id']} has different id translated_suggestions")
        if type(b_sorted[i]['suggestion']) != str or not b_sorted[i]['suggestion'].strip():
            raise ValueError(f"{a_sorted[i]['id']} has no suggestion")

    return True

async def add_translations(session_local, list_of_translated_suggestions):
    """Write a batch of formatted translations in one database transaction."""
    async with UnitOfWork(session_local) as uow:
        await set_ru_to_en_translations(uow.session, list_of_translated_suggestions)

def format_data_for_DB(translated_list, model):
    """Map translations to database rows with the English language code and model ID."""
    return [
        {
            "suggestion_id": item["id"],
            "text": item["suggestion"],
            "language": "en",
            "model": model,
        }
        for item in translated_list
    ]


async def main():
    """Translate and save batches in ID order until the query returns no rows.

    Advance past a batch after saving it or after both translation attempts fail.
    """
    engine, session_local = create_session_factory(
        constants.SYNC_POOL_SIZE, constants.SYNC_MAX_OVERFLOW, constants.SYNC_POOL_TIMEOUT,
    )
    success_suggestions = 0
    fail_counter = 0
    model = constants.NIM_MODEL
    last_seen_id = 0
    try:
        while True:

            list_of_suggestions = await get_suggestions_batch(session_local, last_seen_id)
            if not list_of_suggestions:
                break
            max_batch_id = max(item['id'] for item in list_of_suggestions)


            translated_list = await asyncio.to_thread(translate_suggestions, list_of_suggestions)
            if translated_list is None:
                fail_counter += len(list_of_suggestions)
                last_seen_id = max_batch_id
                logger.warning(f"ID {max_batch_id}. Translation failed after two attempts")
                continue

            success_suggestions += len(list_of_suggestions)
            formatted_translated_list = format_data_for_DB(translated_list, model)
            await add_translations(session_local, formatted_translated_list)
            last_seen_id = max_batch_id

        logger.success(f"Translated {success_suggestions} suggestions; failed to translate {fail_counter} times. Ending the program")
    except Exception:
        logger.exception("Error")
    finally:
        await engine.dispose()

if __name__ == "__main__":
    asyncio.run(main())