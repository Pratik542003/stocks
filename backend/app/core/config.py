from functools import lru_cache
from typing import Annotated, Literal

from pydantic import Field, field_validator, model_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict

INSECURE_DEFAULT_SECRET = "change-me-in-production"


class Settings(BaseSettings):
    """Application settings, loaded from environment variables and `.env`."""

    model_config = SettingsConfigDict(
        env_file=".env", env_file_encoding="utf-8", extra="ignore"
    )

    app_name: str = "Indian Stock Market Intelligence API"
    app_env: Literal["development", "test", "production"] = "development"
    debug: bool = False

    log_level: str = "INFO"
    log_json: bool = True

    # SQLite keeps local development dependency-free; use PostgreSQL in deployment.
    database_url: str = "sqlite+aiosqlite:///./stock_intel.db"
    db_pool_size: int = Field(10, ge=1)
    db_max_overflow: int = Field(20, ge=0)
    db_pool_timeout: int = Field(30, ge=1)
    db_pool_recycle: int = Field(1800, ge=-1)
    db_echo: bool = False

    # Redis is optional. When unset (or unreachable) the app falls back to in-process state.
    redis_url: str | None = None

    secret_key: str = INSECURE_DEFAULT_SECRET
    jwt_algorithm: str = "HS256"
    access_token_expire_minutes: int = Field(60, ge=1)
    allow_registration: bool = True

    cors_origins: Annotated[list[str], NoDecode] = ["http://localhost:5173"]

    rate_limit_enabled: bool = True
    rate_limit_requests: int = Field(120, ge=1)
    rate_limit_window_seconds: int = Field(60, ge=1)
    # Only enable behind a trusted reverse proxy; otherwise clients can spoof their IP.
    trust_proxy_headers: bool = False

    health_check_timeout_seconds: float = Field(2.0, gt=0)

    # --- News ingestion ---
    scheduler_enabled: bool = False
    # Identify yourself to publishers; add a contact URL/email you control.
    news_user_agent: str = "StockIntelBot/0.1 (research project)"
    http_timeout_seconds: float = Field(20.0, gt=0)
    http_max_retries: int = Field(3, ge=0, le=10)
    http_backoff_seconds: float = Field(1.0, ge=0)
    news_cache_ttl_seconds: int = Field(300, ge=0)
    respect_robots_txt: bool = True
    news_initial_lookback_hours: int = Field(24, ge=1)
    dedupe_similarity_threshold: float = Field(0.85, gt=0, le=1)
    dedupe_window_hours: int = Field(72, ge=1)
    newsapi_key: str | None = None

    @field_validator("newsapi_key", mode="before")
    @classmethod
    def _blank_key_is_none(cls, value: str | None) -> str | None:
        return value or None

    @field_validator("database_url")
    @classmethod
    def _normalise_database_url(cls, value: str) -> str:
        """Map plain driver-less URLs to the async drivers this project ships."""
        if value.startswith("postgres://"):
            value = "postgresql://" + value[len("postgres://") :]
        if value.startswith("postgresql://"):
            return "postgresql+asyncpg://" + value[len("postgresql://") :]
        if value.startswith("sqlite:"):
            return "sqlite+aiosqlite:" + value[len("sqlite:") :]
        return value

    @field_validator("redis_url", mode="before")
    @classmethod
    def _blank_redis_is_none(cls, value: str | None) -> str | None:
        return value or None

    @field_validator("cors_origins", mode="before")
    @classmethod
    def _split_origins(cls, value: object) -> object:
        if isinstance(value, str):
            return [origin.strip() for origin in value.split(",") if origin.strip()]
        return value

    @model_validator(mode="after")
    def _enforce_production_safety(self) -> "Settings":
        if self.app_env == "production":
            if self.secret_key == INSECURE_DEFAULT_SECRET or len(self.secret_key) < 32:
                raise ValueError(
                    "SECRET_KEY must be set to a random value of at least 32 characters in production"
                )
            if "*" in self.cors_origins:
                raise ValueError("CORS_ORIGINS must list explicit origins in production")
        return self

    @property
    def is_sqlite(self) -> bool:
        return self.database_url.startswith("sqlite")


@lru_cache
def get_settings() -> Settings:
    return Settings()
