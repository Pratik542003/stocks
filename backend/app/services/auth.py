from fastapi.concurrency import run_in_threadpool
from sqlalchemy.exc import IntegrityError

from app.core.config import Settings
from app.core.exceptions import AppError, ConflictError, UnauthorizedError
from app.core.security import (
    DUMMY_PASSWORD_HASH,
    create_access_token,
    hash_password,
    verify_password,
)
from app.models.user import User
from app.repositories.users import UserRepository
from app.schemas.user import TokenResponse, UserCreate


class AuthService:
    def __init__(self, users: UserRepository, settings: Settings) -> None:
        self.users = users
        self.settings = settings

    async def register(self, data: UserCreate) -> User:
        if not self.settings.allow_registration:
            raise AppError(403, "registration_disabled", "Registration is disabled")
        if await self.users.get_by_email(data.email):
            raise ConflictError("email_already_registered", "Email is already registered")
        # scrypt is CPU-bound; keep it off the event loop.
        hashed = await run_in_threadpool(hash_password, data.password)
        user = User(email=data.email, hashed_password=hashed, full_name=data.full_name)
        try:
            return await self.users.add(user)
        except IntegrityError as exc:  # concurrent registration of the same email
            raise ConflictError("email_already_registered", "Email is already registered") from exc

    async def authenticate(self, email: str, password: str) -> TokenResponse:
        user = await self.users.get_by_email(email)
        stored = user.hashed_password if user else DUMMY_PASSWORD_HASH
        valid = await run_in_threadpool(verify_password, password, stored)
        if not user or not valid or not user.is_active:
            raise UnauthorizedError("Incorrect email or password")
        token, expires_in = create_access_token(str(user.id), self.settings)
        return TokenResponse(access_token=token, expires_in=expires_in)
