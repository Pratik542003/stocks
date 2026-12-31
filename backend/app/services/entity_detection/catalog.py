from app.services.entity_detection.matcher import AliasIndex
from app.services.entity_detection.types import CompanyInfo
from app.services.entity_detection.universe import SECTOR_DESCRIPTIONS, build_universe


def universe_index() -> tuple[AliasIndex, dict[int, str], dict[str, str]]:
    """The bundled universe as an alias index, without a database.

    Returns (index, company_profiles keyed by company id, sector descriptions). Company ids are
    1..N in snapshot order, which is fine for tests and offline experiments.
    """
    rows = []
    profiles: dict[int, str] = {}
    for company_id, spec in enumerate(build_universe(), start=1):
        info = CompanyInfo(company_id, spec.ticker, spec.name, spec.sector, spec.profile)
        rows.append((info, spec.aliases))
        profiles[company_id] = spec.profile
    return AliasIndex.from_rows(rows), profiles, dict(SECTOR_DESCRIPTIONS)
