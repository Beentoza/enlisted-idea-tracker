import asyncio

import constants
from helpers.logger import internal_logger as logger


def take_update():
    return None


def serialize(update):
    return ""


def ask_gemini(payload):
    return ""


def validate_answer(response):
    return None


def store_patchnotes(update, patchnotes):
    return 0


async def launch_patchnotes(worker_no: int = 0) -> None:
    tag = f"{constants.LLM_MODEL}#{worker_no}"
    logger.info(f"{tag} started work")
    while True:
        update = await asyncio.to_thread(take_update)
        if update is None:
            logger.info(f"{tag}: no free updates left, band is closed")
            break

        payload = await asyncio.to_thread(serialize, update)

        response = await asyncio.to_thread(ask_gemini, payload)

        patchnotes = await asyncio.to_thread(validate_answer, response)

        await asyncio.to_thread(store_patchnotes, update, patchnotes)


async def router() -> None:
    logger.info("Router started work")
    await asyncio.gather(
        *[launch_patchnotes(i) for i in range(constants.PATCH_WORKERS)],
    )


if __name__ == "__main__":
    asyncio.run(router())
