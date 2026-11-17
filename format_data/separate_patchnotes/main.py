import argparse
import asyncio
import json
import constants
from helpers.logger import internal_logger as logger
from database.db_functions import db_patchnote
from database.factory import create_session_factory
from database.uow import UnitOfWork
from google.genai import types
from get_data.gather_news import fetch
from format_data.separate_patchnotes import validate_response, AI_request


async def take_update(*, session_local, lang="ru"):
    """Taking update topic which is not taken yet or failed"""
    logger.debug("Called function")
    async with UnitOfWork(session_local) as uow:
        data = await db_patchnote.get_topic(uow.session, lang=lang) # id, title, text, images
        if data is not None:
            await db_patchnote.update_topic(uow.session, data[0])

    if data:
        logger.debug(f"Took topic {data[0]}")

        return {
            "id": data[0],
            "title": data[1],
            "text": data[2],
            "images": data[3]
        }
    else:
        return None



def _image_part(url):
    got = fetch.get_bytes(url)
    if got is None:
        return None
    return types.Part.from_bytes(data=got[0], mime_type=got[1])


def serialize(data):
    """
    Making form of text|image|text|text|image instead of text|text|text|image|image
    Giving all context as it was provided in original topic.
    AI can accept text in list
    """
    final_text = []
    sent_blocks, sent_images = {}, {}
    final_text.append(f"[title] {data['title']}")
    paragraphs = data['text'].split('\n')
    images = data['images']
    if isinstance(images, str):
        images = json.loads(images)

    for i in range(len(paragraphs) + 1):
        for n in range(len(images)):
            if images[n]['after'] != i:
                continue
            part = _image_part(images[n]['url'])
            if part is None:
                logger.warning(f"img{n} gone, skipped: {images[n]['url']}")
                continue
            final_text.append(f"[img{n+1}] {images[n]['url']}")
            final_text.append(part)
            sent_images[f"img{n+1}"] = images[n]['url']
        if i < len(paragraphs):
            final_text.append(f'[b{i+1}] {paragraphs[i]}')
            sent_blocks[f"b{i+1}"] = paragraphs[i]

    return final_text, sent_blocks, sent_images


def validate_answer(response, sent_blocks, sent_images):
    return validate_response.format_answer(response, sent_blocks, sent_images)


async def store_patchnotes(note_id, blocks, patchnotes, *, session_local):
    async with UnitOfWork(session_local) as uow:
        return await db_patchnote.successful_patchnote(uow.session, note_id, blocks, patchnotes)


async def drop_patchnote(note_id, *, session_local):
    async with UnitOfWork(session_local) as uow:
        await db_patchnote.failed_patchnote(uow.session, note_id)


async def sweep_orphans(*, session_local) -> None:
    """If bug happened and update didn't get a status within
    constants.PATCH_DEADLINE_MIN minutes, we're clearing it: removing took_at and status"""
    logger.info("Cleaner started work")
    while True:

        async with UnitOfWork(session_local) as uow:
            rows = await db_patchnote.get_bugged_updates(uow.session, constants.PATCH_DEADLINE_MIN)
            for (news_id,) in rows:
                await db_patchnote.release_patchnote(uow.session, news_id)

        await asyncio.sleep(constants.PATCH_SWEEPER_POLL_SEC)


async def launch_patchnotes(worker_no: int = 0, *, session_local, lang="ru") -> None:
    tag = f"{constants.LLM_MODEL}#{worker_no}"
    logger.info(f"{tag} started work")
    while True:
        data = await take_update(session_local=session_local, lang=lang)
        if data is None:
            logger.info(f"{tag}: no free updates left, band is closed")
            break

        request_text, sent_blocks, sent_images = await asyncio.to_thread(serialize, data)
        logger.info(f"{tag}: update {data['id']} serialized into {len(request_text)} parts")

        ai_response = await asyncio.to_thread(AI_request.separate, request_text, lang)

        edits, blocks, fail_reason = await asyncio.to_thread(
            validate_answer, ai_response, sent_blocks, sent_images)

        if edits is None:
            logger.warning(f"{tag}: update {data['id']} dropped: {fail_reason}")
            await drop_patchnote(data['id'], session_local=session_local)
        else:
            stored = await store_patchnotes(data['id'], blocks, edits, session_local=session_local)
            logger.success(f"{tag}: update {data['id']} stored {stored} patchnotes "
                           f"from {len(blocks)} blocks")

        await asyncio.sleep(constants.PATCH_SLEEP_SEC)


async def router(lang="ru") -> None:
    engine, session_local = create_session_factory(
        constants.ASYNC_POOL_SIZE, constants.ASYNC_MAX_OVERFLOW, constants.ASYNC_POOL_TIMEOUT,
    )
    try:
        logger.info("Router started work")
        sweeper = asyncio.create_task(sweep_orphans(session_local=session_local))
        workers = [asyncio.create_task(launch_patchnotes(i, session_local=session_local, lang=lang))
                   for i in range(constants.PATCH_WORKERS)]
        tasks = [sweeper, *workers]
        try:
            await asyncio.gather(*workers)
        finally:
            for task in tasks:
                if not task.done():
                    task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
            await asyncio.get_running_loop().shutdown_default_executor()
        logger.info("All workers are done, cleaner stopped")
    finally:
        await engine.dispose()


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--lang", choices=("ru", "en"), default="ru")
    asyncio.run(router(parser.parse_args().lang))
