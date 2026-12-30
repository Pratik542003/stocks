import logging

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import seed_data
from app.models import Company, CompanyAlias, MarketIndex, NewsSource, Sector
from app.services.entity_detection.normalize import normalize_alias, slugify

logger = logging.getLogger(__name__)


async def seed_reference_data(session: AsyncSession) -> dict[str, int]:
    """Insert missing reference rows. Idempotent: existing rows are never modified."""
    created = {"sectors": 0, "indices": 0, "sources": 0, "companies": 0, "aliases": 0}

    existing_sectors = {s.name: s for s in (await session.scalars(select(Sector))).all()}
    for name, index_symbol in seed_data.SECTORS:
        if name not in existing_sectors:
            sector = Sector(name=name, slug=slugify(name), index_symbol=index_symbol)
            session.add(sector)
            existing_sectors[name] = sector
            created["sectors"] += 1
    await session.flush()

    existing_indices = set((await session.scalars(select(MarketIndex.symbol))).all())
    for symbol, name, provider_symbol, is_benchmark in seed_data.MARKET_INDICES:
        if symbol not in existing_indices:
            session.add(
                MarketIndex(
                    symbol=symbol,
                    name=name,
                    provider_symbol=provider_symbol,
                    is_benchmark=is_benchmark,
                )
            )
            created["indices"] += 1

    existing_sources = set((await session.scalars(select(NewsSource.slug))).all())
    for slug, name, stype, url, credibility, needs_key, interval, notes in seed_data.NEWS_SOURCES:
        if slug not in existing_sources:
            session.add(
                NewsSource(
                    slug=slug,
                    name=name,
                    source_type=stype,
                    base_url=url or None,
                    credibility_score=credibility,
                    requires_api_key=needs_key,
                    fetch_interval_minutes=interval,
                    license_notes=notes,
                    is_active=slug not in seed_data.INACTIVE_BY_DEFAULT,
                )
            )
            created["sources"] += 1

    existing_companies = {c.ticker: c for c in (await session.scalars(select(Company))).all()}
    for ticker, name, bse_code, sector_name, aliases in seed_data.COMPANIES:
        company = existing_companies.get(ticker)
        if company is None:
            company = Company(
                ticker=ticker,
                name=name,
                bse_code=bse_code,
                provider_symbol=f"{ticker}.NS",
                sector=existing_sectors[sector_name],
                aliases=[],
            )
            session.add(company)
            created["companies"] += 1
        known = {a.normalized_alias for a in company.aliases}
        for alias, alias_type, ambiguous in aliases:
            normalized = normalize_alias(alias)
            if normalized not in known:
                company.aliases.append(
                    CompanyAlias(
                        alias=alias,
                        normalized_alias=normalized,
                        alias_type=alias_type,
                        is_ambiguous=ambiguous,
                    )
                )
                known.add(normalized)
                created["aliases"] += 1

    await session.flush()
    logger.info("reference data seeded", extra=created)
    return created
