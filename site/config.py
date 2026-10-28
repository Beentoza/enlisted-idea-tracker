from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """
    get all data from .env file (database, user, password_hashed, sercret_key)
    When user trying to log in, check it with our data
    """
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    database_uri: str

    admin_username: str
    admin_password_hash: str
    jwt_secret_key: str
    jwt_algorithm: str = "HS256"
    jwt_expire_minutes: int = 90
    cookie_secure: bool = False

    # local development: /docs and /openapi.json are on only when this is true.
    # on the server they stay off, so the API map (including /admin/*) is not public
    debug: bool = False

    # last month shown on monthly charts ("YYYY-MM"): the data dump ends mid-month,
    # so a partial month would look like a sudden drop. Move it after each new dump
    data_end_month: str = "2026-06"

    # visit stats are bucketed into hours/days/months of this timezone, not UTC,
    # so "a day" on the admin chart is a Moscow day
    stats_timezone: str = "Europe/Moscow"


@lru_cache
def get_settings() -> Settings:
    """Build Settings once and cache it, so .env is read only on first call"""
    return Settings()
