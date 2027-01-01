from typing import Annotated

from fastapi import APIRouter, Depends, status
from fastapi.security import OAuth2PasswordRequestForm

from app.api.deps import CurrentUser, DbSession, SettingsDep
from app.repositories.users import UserRepository
from app.schemas.common import ErrorResponse
from app.schemas.user import ProfileUpdate, TokenResponse, UserCreate, UserRead
from app.services.auth import AuthService

router = APIRouter(prefix="/auth", tags=["Auth"])


def _service(session: DbSession, settings: SettingsDep) -> AuthService:
    return AuthService(UserRepository(session), settings)


@router.post(
    "/register",
    response_model=UserRead,
    status_code=status.HTTP_201_CREATED,
    summary="Create an account",
    responses={409: {"model": ErrorResponse}, 403: {"model": ErrorResponse}},
)
async def register(data: UserCreate, service: Annotated[AuthService, Depends(_service)]):
    return await service.register(data)


@router.post(
    "/token",
    response_model=TokenResponse,
    summary="Obtain a bearer token (OAuth2 password flow; `username` is the email)",
    responses={401: {"model": ErrorResponse}},
)
async def token(
    form: Annotated[OAuth2PasswordRequestForm, Depends()],
    service: Annotated[AuthService, Depends(_service)],
):
    return await service.authenticate(form.username, form.password)


@router.get(
    "/me",
    response_model=UserRead,
    summary="Current user",
    responses={401: {"model": ErrorResponse}},
)
async def me(user: CurrentUser):
    return user


@router.patch(
    "/me",
    response_model=UserRead,
    summary="Update your profile (name, Telegram chat id for alerts)",
    responses={401: {"model": ErrorResponse}},
)
async def update_me(body: ProfileUpdate, user: CurrentUser, session: DbSession):
    fields = body.model_fields_set
    if "full_name" in fields:
        user.full_name = body.full_name
    if "telegram_chat_id" in fields:
        user.telegram_chat_id = body.telegram_chat_id
    await session.flush()
    return user
