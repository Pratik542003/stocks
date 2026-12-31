import logging

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import seed_data
from app.models import Company, CompanyAlias, MarketIndex, NewsSource, Sector
from app.services.entity_detection.normalize import normalize_alias, slugify
from app.services.entity_detection.universe import (
    EXTRA_SECTORS,
    SECTOR_DESCRIPTIONS,
    build_universe,
)

logger = logging.getLogger(__name__)


async def seed_reference_data(session: AsyncSession) -> dict[str, int]:
    """Insert missing reference rows and bring the tracked universe up to date.

    Sectors, indices and news sources are only inserted when missing. Universe companies
    (NIFTY 50 + NIFTY Bank + SENSEX, each once) are upserted from the bundled snapshot, and
    companies that left the universe are deactivated, never deleted.
    """
    created = {"sectors": 0, "indices": 0, "sources": 0, "companies": 0, "aliases": 0,
               "companies_deactivated": 0}  # fmt: skip

    existing_sectors = {s.name: s for s in (await session.scalars(select(Sector))).all()}
    sector_specs = [*seed_data.SECTORS, *((name, None) for name in EXTRA_SECTORS)]
    for name, index_symbol in sector_specs:
        sector = existing_sectors.get(name)
        if sector is None:
            sector = Sector(name=name, slug=slugify(name), index_symbol=index_symbol)
            session.add(sector)
            existing_sectors[name] = sector
            created["sectors"] += 1
        if not sector.description:
            sector.description = SECTOR_DESCRIPTIONS.get(name)
    await session.flush()

    existing_indices = {i.symbol: i for i in (await session.scalars(select(MarketIndex))).all()}
    for symbol, name, provider_symbol, is_benchmark in seed_data.MARKET_INDICES:
        if symbol not in existing_indices:
            index = MarketIndex(
                symbol=symbol, name=name, provider_symbol=provider_symbol, is_benchmark=is_benchmark
            )
            session.add(index)
            existing_indices[symbol] = index
            created["indices"] += 1
    for symbol, name, provider_symbol, sector_name in seed_data.SECTOR_INDICES:
        index = existing_indices.get(symbol)
        if index is None:
            index = MarketIndex(symbol=symbol, name=name, provider_symbol=provider_symbol, is_benchmark=False)
            session.add(index)
            existing_indices[symbol] = index
            created["indices"] += 1
        if index.sector_id is None and sector_name in existing_sectors:
            index.sector_id = existing_sectors[sector_name].id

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
    universe = build_universe()
    for spec in universe:
        company = existing_companies.get(spec.ticker)
        if company is None:
            company = Company(ticker=spec.ticker, aliases=[])
            session.add(company)
            existing_companies[spec.ticker] = company
            created["companies"] += 1
        company.name = spec.name
        company.isin = spec.isin
        company.nse_industry = spec.nse_industry
        company.provider_symbol = spec.provider_symbol
        company.sector = existing_sectors[spec.sector]
        company.in_nifty50, company.in_niftybank, company.in_sensex = (
            spec.in_nifty50, spec.in_niftybank, spec.in_sensex,
        )  # fmt: skip
        company.is_active = True
        if spec.bse_code:
            company.bse_code = spec.bse_code

        known = {a.normalized_alias: a for a in company.aliases}
        for alias, alias_type, ambiguous in spec.aliases:
            normalized = normalize_alias(alias)
            current = known.get(normalized)
            if current is None:
                company.aliases.append(
                    CompanyAlias(
                        alias=alias,
                        normalized_alias=normalized,
                        alias_type=alias_type,
                        is_ambiguous=ambiguous,
                    )
                )
                created["aliases"] += 1
            else:  # the curated mapping is the source of truth for type and ambiguity
                current.alias_type, current.is_ambiguous = alias_type, ambiguous

    in_universe = {spec.ticker for spec in universe}
    for ticker, company in existing_companies.items():
        if ticker not in in_universe and company.is_active:
            company.is_active = False
            company.in_nifty50 = company.in_niftybank = company.in_sensex = False
            created["companies_deactivated"] += 1

    await session.flush()
    logger.info("reference data seeded", extra=created)
    return created
