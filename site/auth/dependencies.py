from fastapi import Cookie, Depends, HTTPException, status

from auth.security import decode_access_token
from config import Settings, get_settings


async def get_current_admin(
    access_token: str | None = Cookie(default=None),
    settings: Settings = Depends(get_settings),
) -> str:
    """Check for admin"""
    if access_token is None: # if cookie is None
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Не авторизован")

    username = decode_access_token(access_token, settings)
    if username is None: # If token expired or not valid
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Недействительный токен")

    # give access
    return username
