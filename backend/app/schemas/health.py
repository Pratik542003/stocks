from typing import Literal

from pydantic import BaseModel

from app.schemas.common import UTCDatetime

ComponentState = Literal["ok", "degraded", "down", "disabled"]


class ComponentHealth(BaseModel):
    status: ComponentState
    latency_ms: float | None = None
    detail: str | None = None


class HealthResponse(BaseModel):
    status: Literal["ok", "degraded", "unhealthy"]
    version: str
    environment: str
    timestamp_utc: UTCDatetime
    timestamp_ist: str
    display_timezone: str
    components: dict[str, ComponentHealth]
