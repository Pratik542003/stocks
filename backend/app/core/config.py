from functools import lru_cache
from typing import Annotated, Any, Literal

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

    # --- Sentiment ---
    # "auto" uses FinBERT when torch and transformers are installed, else the word-list baseline.
    sentiment_backend: Literal["auto", "finbert", "lexicon"] = "auto"
    # NOTE: ProsusAI/finbert is licensed CC BY-NC-SA 4.0 (non-commercial). Swap in a
    # permissively licensed three-class sentiment model for commercial use.
    finbert_model_name: str = "ProsusAI/finbert"
    finbert_revision: str | None = None  # pin a Hugging Face commit for reproducibility
    sentiment_max_length: int = Field(256, ge=16, le=512)
    # Characters of the article summary appended to the headline for classification (0 = headline only).
    sentiment_summary_chars: int = Field(300, ge=0, le=2000)
    sentiment_batch_size: int = Field(16, ge=1, le=128)
    torch_num_threads: int | None = Field(None, ge=1)
    sentiment_after_ingest: bool = True  # scheduler: analyse new articles after each fetch
    sentiment_run_limit: int = Field(200, ge=1)
    # Overrides for scoring weights/parameters, e.g. {"recency_half_life_hours": 12}.
    score_config: dict[str, Any] = {}

    # --- Company and sector detection ---
    # "auto" enables each optional model when its packages are installed; failures then degrade
    # to dictionary-only detection. An explicit value makes failures errors.
    entity_ner_backend: Literal["auto", "transformers", "none"] = "auto"
    entity_ner_model: str = "dslim/bert-base-NER"  # MIT licence
    entity_semantic_backend: Literal["auto", "sentence-transformers", "none"] = "auto"
    entity_embedding_model: str = "sentence-transformers/all-MiniLM-L6-v2"  # Apache-2.0
    entity_semantic_threshold: float = Field(0.38, gt=0, lt=1)
    entity_after_ingest: bool = True  # scheduler: detect entities after each fetch
    entity_run_limit: int = Field(200, ge=1)

    # --- Event classification and impact assessment ---
    # Event embeddings follow ENTITY_SEMANTIC_BACKEND (the same embedding model is reused).
    # Overrides for impact thresholds/weights, e.g. {"high": 0.45, "indirect_factor": 0.7}.
    impact_config: dict[str, Any] = {}
    impact_after_ingest: bool = True  # scheduler: classify events and assess impact after each fetch
    impact_run_limit: int = Field(200, ge=1)

    # --- Market data ---
    # "yahoo" uses the free, unofficial Yahoo Finance endpoints via yfinance (personal and
    # non-commercial use; NSE data is delayed). "sample" is a synthetic generator for offline demos.
    market_provider: Literal["yahoo", "sample"] = "yahoo"
    market_daily_lookback_days: int = Field(730, ge=30, le=3650)  # first-time daily backfill
    market_delay_minutes: int = Field(15, ge=0, le=240)  # how long a bar is treated as provisional
    market_concurrency: int = Field(3, ge=1, le=16)
    market_request_delay_seconds: float = Field(0.25, ge=0)
    market_max_retries: int = Field(2, ge=0, le=6)
    market_retry_backoff_seconds: float = Field(1.0, ge=0)
    market_after_close_enabled: bool = True  # scheduler: refresh daily prices after the close
    market_after_close_hour_ist: int = Field(16, ge=0, le=23)
    market_after_close_minute_ist: int = Field(30, ge=0, le=59)

    @field_validator("newsapi_key", "finbert_revision", "torch_num_threads", mode="before")
    @classmethod
    def _blank_is_none(cls, value: str | None) -> str | None:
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
