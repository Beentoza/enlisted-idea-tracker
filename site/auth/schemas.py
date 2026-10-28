from datetime import datetime

from pydantic import BaseModel, ConfigDict


class LoginResponse(BaseModel):
    model_config = ConfigDict(frozen=True)
    username: str
    expires_at: datetime
