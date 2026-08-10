from helpers.logger import internal_logger as logger
import asyncio
from annotation.parts import sweep_orphans, launch_slm, launch_llm
import constants


async def router() -> None:
    logger.info("Router started work")
    await asyncio.gather(
        sweep_orphans(),
        launch_llm(),
        # because SLM answering slowly (3-4 minutes), we're sending a stream of requests
        *[launch_slm(i) for i in range(constants.SLM_WORKERS)],
    )

if __name__ == "__main__":
    asyncio.run(router())
