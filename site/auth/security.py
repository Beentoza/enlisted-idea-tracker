from datetime import datetime, timedelta, timezone

import bcrypt
from jose import JWTError, jwt

from config import Settings


def verify_password(plain_password: str, password_hash: str) -> bool:
    """Check plain password against the stored bcrypt hash"""
    return bcrypt.checkpw(plain_password.encode(), password_hash.encode())


def create_access_token(username: str, settings: Settings) -> str:
    """Build a signed JWT for the given username with an expiry"""
    expires_at = datetime.now(timezone.utc) + timedelta(minutes=settings.jwt_expire_minutes)
    payload = {"sub": username, "exp": expires_at}
    return jwt.encode(payload, settings.jwt_secret_key, algorithm=settings.jwt_algorithm)


def decode_access_token(token: str, settings: Settings) -> str | None:
    """Check if user token is valid and not expired (function inside checks it itself)"""
    try:
        payload = jwt.decode(token, settings.jwt_secret_key, algorithms=[settings.jwt_algorithm])
    except JWTError:
        return None
    return payload.get("sub")
