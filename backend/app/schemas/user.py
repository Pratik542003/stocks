from pydantic import EmailStr, Field, field_validator

from app.schemas.common import APIModel, UTCDatetime


class UserCreate(APIModel):
    email: EmailStr
    password: str = Field(min_length=8, max_length=128)
    full_name: str | None = Field(default=None, max_length=200)

    @field_validator("email")
    @classmethod
    def _lower_email(cls, value: str) -> str:
        return value.lower()


class UserRead(APIModel):
    id: int
    email: EmailStr
    full_name: str | None
    is_active: bool
    telegram_chat_id: str | None = None
    created_at: UTCDatetime


class ProfileUpdate(APIModel):
    full_name: str | None = Field(None, max_length=200)
    telegram_chat_id: str | None = Field(
        None, max_length=64, pattern=r"^-?\d{1,20}$|^@[A-Za-z0-9_]{5,32}$",
        description="Your Telegram chat id (numeric) or @channelname; send null to clear it. "
        "Check delivery with `POST /alerts/test`",
    )


class TokenResponse(APIModel):
    access_token: str
    token_type: str = "bearer"
    expires_in: int
