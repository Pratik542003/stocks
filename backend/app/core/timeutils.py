from datetime import UTC, datetime
from zoneinfo import ZoneInfo

from app.core.constants import DISPLAY_TIMEZONE

IST = ZoneInfo(DISPLAY_TIMEZONE)


def utc_now() -> datetime:
    return datetime.now(UTC)


def ensure_utc(value: datetime) -> datetime:
    """Return a timezone-aware UTC datetime. Naive values are rejected to avoid silent bugs."""
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError("Naive datetime is not allowed; supply a timezone-aware value")
    return value.astimezone(UTC)


def to_ist(value: datetime) -> datetime:
    return ensure_utc(value).astimezone(IST)


def to_utc_iso(value: datetime) -> str:
    """ISO-8601 in UTC with a trailing 'Z', e.g. 2026-01-05T04:00:00Z."""
    return ensure_utc(value).isoformat().replace("+00:00", "Z")
