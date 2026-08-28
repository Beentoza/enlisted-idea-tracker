import asyncio
import json
import constants
from helpers.logger import internal_logger as logger
from database.db_functions import db_patchnote
from database.uow import UnitOfWork
from google.genai import types
from architect.gather_news import fetch
from helpers.AI_requests import LLM_request
from architect.separate_patchnotes import AI_request

def take_update():
    """Taking update topic which is not taken yet or failed"""
    logger.debug("Called function")
    with UnitOfWork() as uow:
        data = db_patchnote.get_topic(uow.session) # id, title, text, images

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
    final_text.append(f"#TITLE: {data['title']}")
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
        data = take_update()
        if data is None:
            logger.info(f"{tag}: no free updates left, band is closed")
            break

        request_text, sent_blocks, sent_images = serialize(data)
        logger.info(f"{tag}: update {data['id']} serialized into {len(request_text)} parts")

        ai_response = AI_request.cut(request_text)



        # validate TODO
        # send into DB TODO

        # response = await asyncio.to_thread(ask_gemini, payload)
        #
        # patchnotes = await asyncio.to_thread(validate_answer, response)
        #
        # await asyncio.to_thread(store_patchnotes, update, patchnotes)


async def router() -> None:
    logger.info("Router started work")
    await asyncio.gather(
        *[launch_patchnotes(i) for i in range(constants.PATCH_WORKERS)],
    )

#
# if __name__ == "__main__":
#     asyncio.run(router())
