from typing import AsyncGenerator

from db.uow import UnitOfWork


async def get_uow() -> AsyncGenerator[UnitOfWork, None]:
    """In nearly every http function open session in way
    function(uow: UnitOfWork = Depends(get_uow))

    FastAPI calls this function and open session.
     At the end of the function it calls second time and session closes itself
    """
    async with UnitOfWork() as uow:
        yield uow
