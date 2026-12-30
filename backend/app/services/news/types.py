from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any


@dataclass
class RawArticle:
    """An article as published by a source, before validation and deduplication."""

    title: str
    url: str
    published_at: datetime  # timezone-aware UTC; the source's publication time, never fetch time
    summary: str | None = None
    content: str | None = None
    author: str | None = None
    language: str = "en"
    publisher: str | None = None
    precision: str = "datetime"  # "datetime" or "date" (see parse_published)
    metadata: dict[str, Any] = field(default_factory=dict)


@dataclass
class FetchOutput:
    articles: list[RawArticle] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)
    skipped_invalid: int = 0

    @property
    def ok(self) -> bool:
        return not self.errors


class SourceUnavailable(Exception):
    """The source cannot run right now for a non-error reason (e.g. no API key configured)."""


class Fetcher(ABC):
    """Fetches articles from one news source. Implementations must not raise for a single
    bad record or feed; they report problems through `FetchOutput`."""

    @abstractmethod
    async def fetch(self, *, since: datetime, until: datetime | None) -> FetchOutput: ...
