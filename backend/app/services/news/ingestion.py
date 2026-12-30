import logging
import time
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import datetime, timedelta

from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.core.timeutils import utc_now
from app.models.enums import SourceType
from app.models.news import NewsArticle, NewsSource
from app.repositories.news import NewsRepository
from app.services.news.dedup import DuplicateIndex
from app.services.news.fetchers.registry import FetcherFactory
from app.services.news.text import title_hash, url_hash
from app.services.news.types import RawArticle, SourceUnavailable

logger = logging.getLogger(__name__)

MAX_URL_LENGTH = 2000
FUTURE_TOLERANCE = timedelta(hours=1)
SOURCE_OVERLAP = timedelta(hours=1)  # re-read a little history so a missed window is recovered
# Official sources publish templated titles that differ by one word yet are distinct documents.
FUZZY_DEDUP_SOURCE_TYPES = {SourceType.RSS, SourceType.GDELT, SourceType.API, SourceType.SAMPLE}


@dataclass
class IngestStats:
    source: str
    status: str = "success"  # success | partial | failed | skipped
    fetched: int = 0
    inserted: int = 0
    duplicates_linked: int = 0  # subset of `inserted`: stored but linked to earlier coverage
    skipped_existing: int = 0
    skipped_invalid: int = 0
    skipped_out_of_range: int = 0
    errors: list[str] = field(default_factory=list)
    duration_ms: float = 0.0


class IngestionService:
    """Fetches, validates, deduplicates and stores articles. The caller commits the session."""

    def __init__(self, settings: Settings, factory: FetcherFactory) -> None:
        self.settings = settings
        self.factory = factory

    async def ingest_sources(
        self,
        session: AsyncSession,
        slugs: Sequence[str] | None = None,
        *,
        since: datetime | None = None,
        until: datetime | None = None,
    ) -> list[IngestStats]:
        repo = NewsRepository(session)
        sources = (
            await repo.get_sources_by_slugs(slugs) if slugs else await repo.list_sources(active_only=True)
        )
        return [await self.ingest_source(session, s, since=since, until=until) for s in sources]

    async def ingest_source(
        self,
        session: AsyncSession,
        source: NewsSource,
        *,
        since: datetime | None = None,
        until: datetime | None = None,
    ) -> IngestStats:
        started = time.perf_counter()
        now = utc_now()
        stats = IngestStats(source=source.slug)
        explicit_range = since is not None or until is not None

        fetcher = self.factory.build(source)
        if fetcher is None:
            return self._finish(source, stats, now, started, "skipped", "no automated fetcher")

        effective_since = since or (
            source.last_success_at - SOURCE_OVERLAP
            if source.last_success_at
            else now - timedelta(hours=self.settings.news_initial_lookback_hours)
        )
        try:
            output = await fetcher.fetch(since=effective_since, until=until)
        except SourceUnavailable as exc:
            return self._finish(source, stats, now, started, "skipped", str(exc))
        except Exception as exc:  # a broken fetcher must never take down the scheduler
            logger.exception("fetcher crashed", extra={"source": source.slug})
            stats.errors.append(f"unexpected error: {type(exc).__name__}")
            return self._finish(source, stats, now, started, "failed", stats.errors[0])

        stats.fetched = len(output.articles)
        stats.skipped_invalid = output.skipped_invalid
        stats.errors.extend(output.errors)

        accepted = self._validate(
            output.articles,
            now,
            since if explicit_range else None,
            until if explicit_range else None,
            stats,
        )
        try:
            await self._store(session, source, accepted, now, stats)
        except Exception as exc:  # e.g. database error; report it rather than crash the scheduler
            logger.exception("storing articles failed", extra={"source": source.slug})
            stats.errors.append(f"storage error: {type(exc).__name__}")
            stats.inserted = stats.duplicates_linked = 0
            return self._finish(source, stats, now, started, "failed", stats.errors[-1])

        if stats.errors:
            status = "partial" if stats.fetched else "failed"
        else:
            status = "success"
        return self._finish(source, stats, now, started, status, "; ".join(stats.errors))

    def _finish(
        self,
        source: NewsSource,
        stats: IngestStats,
        now: datetime,
        started: float,
        status: str,
        error: str,
    ) -> IngestStats:
        stats.status = status
        stats.duration_ms = round((time.perf_counter() - started) * 1000, 1)
        source.last_fetched_at = now
        source.last_status = status
        source.last_error = error[:500] if error else None
        if status == "success":
            source.last_success_at = now
        logger.info("ingestion finished", extra={**stats.__dict__, "errors": len(stats.errors)})
        return stats

    def _validate(
        self,
        articles: Sequence[RawArticle],
        now: datetime,
        since: datetime | None,
        until: datetime | None,
        stats: IngestStats,
    ) -> list[RawArticle]:
        seen: set[str] = set()
        accepted: list[RawArticle] = []
        for art in articles:
            if (
                not art.title.strip()
                or not art.url.lower().startswith(("http://", "https://"))
                or len(art.url) > MAX_URL_LENGTH
                or art.published_at > now + FUTURE_TOLERANCE
            ):
                stats.skipped_invalid += 1
                continue
            if (since and art.published_at < since) or (until and art.published_at > until):
                stats.skipped_out_of_range += 1
                continue
            digest = url_hash(art.url)
            if digest in seen:
                stats.skipped_existing += 1
                continue
            seen.add(digest)
            accepted.append(art)
        return accepted

    async def _store(
        self,
        session: AsyncSession,
        source: NewsSource,
        articles: list[RawArticle],
        now: datetime,
        stats: IngestStats,
    ) -> None:
        if not articles:
            return
        repo = NewsRepository(session)
        existing = await repo.existing_url_hashes([url_hash(a.url) for a in articles])
        fresh = [a for a in articles if url_hash(a.url) not in existing]
        stats.skipped_existing += len(articles) - len(fresh)
        if not fresh:
            return

        # Oldest first, so the earliest report of a story becomes the canonical article.
        fresh.sort(key=lambda a: a.published_at)
        window = timedelta(hours=self.settings.dedupe_window_hours)
        index = DuplicateIndex(self.settings.dedupe_similarity_threshold, window)
        for art_id, title, t_hash, published, dup_of in await repo.dedup_candidates(
            fresh[0].published_at - window, fresh[-1].published_at + window
        ):
            index.add(dup_of or art_id, title, t_hash, published)

        rows: list[NewsArticle] = []
        fuzzy = source.source_type in FUZZY_DEDUP_SOURCE_TYPES
        for art in fresh:
            t_hash = title_hash(art.title)
            canonical = index.find(art.title, t_hash, art.published_at, fuzzy=fuzzy)
            row = self._to_row(source, art, t_hash, now)
            if isinstance(canonical, NewsArticle):
                row.duplicate_of = canonical
            elif canonical is not None:
                row.duplicate_of_id = canonical
            index.add(canonical if canonical is not None else row, art.title, t_hash, art.published_at)
            rows.append(row)

        inserted = await self._insert(session, rows, stats)
        stats.inserted = len(inserted)
        stats.duplicates_linked = sum(
            1 for r in inserted if r.duplicate_of_id is not None or r.duplicate_of is not None
        )

    async def _insert(
        self, session: AsyncSession, rows: list[NewsArticle], stats: IngestStats
    ) -> list[NewsArticle]:
        """Insert in one savepoint. If another worker raced us on a URL, drop the rows that now
        exist and retry once."""
        for attempt in range(2):
            try:
                async with session.begin_nested():
                    session.add_all(rows)
                    await session.flush()
                return rows
            except IntegrityError:
                if attempt == 1:
                    raise
                existing = await NewsRepository(session).existing_url_hashes(
                    [r.url_hash for r in rows]
                )
                dropped = {id(r) for r in rows if r.url_hash in existing}
                if not dropped:
                    raise
                stats.skipped_existing += len(dropped)
                rows = [r for r in rows if id(r) not in dropped]
                for r in rows:
                    if r.duplicate_of is not None and id(r.duplicate_of) in dropped:
                        r.duplicate_of = None
        return rows

    @staticmethod
    def _to_row(source: NewsSource, art: RawArticle, t_hash: str, now: datetime) -> NewsArticle:
        metadata = {
            **art.metadata,
            "publisher": art.publisher,
            "published_at_precision": art.precision,
        }
        return NewsArticle(
            source_id=source.id,
            title=art.title,
            summary=art.summary,
            content=art.content,
            url=art.url,
            url_hash=url_hash(art.url),
            title_hash=t_hash,
            published_at=art.published_at,
            fetched_at=now,
            author=art.author,
            language=art.language,
            is_sample=source.source_type == SourceType.SAMPLE,
            raw_metadata=metadata,
        )
