from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends, HTTPException, Response, status
from fastapi.security import OAuth2PasswordRequestForm

from auth.schemas import LoginResponse
from auth.security import create_access_token, verify_password
from config import Settings, get_settings

router = APIRouter(prefix="/auth", tags=["auth"])


@router.post("/login", response_model=LoginResponse)
async def login(
    response: Response,
    form_data: OAuth2PasswordRequestForm = Depends(),
    settings: Settings = Depends(get_settings),
):
    """Function to check if user sent valid user and password to log in"""
    if form_data.username != settings.admin_username or not verify_password(
        form_data.password, settings.admin_password_hash
    ):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Неверный логин или пароль")

    # creating for him unique token with expire time
    token = create_access_token(form_data.username, settings)
    expires_at = datetime.now(timezone.utc) + timedelta(minutes=settings.jwt_expire_minutes)

    response.set_cookie(
        key="access_token",
        value=token,
        httponly=True,
        samesite="lax",
        secure=settings.cookie_secure,
        max_age=settings.jwt_expire_minutes * 60,
    )

    return LoginResponse(username=form_data.username, expires_at=expires_at)


@router.post("/logout")
async def logout(response: Response):
    """Clear the access token cookie"""
    response.delete_cookie("access_token")
    return {"detail": "Вы вышли из системы"}
