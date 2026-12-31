"""Regenerate the bundled universe snapshot (NIFTY 50 + NIFTY Bank + SENSEX, deduplicated).

    python -m scripts.refresh_universe
    python -m scripts.refresh_universe --sensex-csv my_sensex.csv   # CSV with Symbol, BSE Code

Writes app/services/entity_detection/universe_snapshot.py. Review the diff, then re-seed:
    python -m scripts.seed_reference_data
"""

import argparse
import asyncio
from datetime import UTC, datetime
from pathlib import Path

from app.core.config import get_settings
from app.core.logging import configure_logging
from app.services.entity_detection.universe_source import (
    NSE_URLS,
    SENSEX_API_URL,
    merge_universe,
    parse_nse_csv,
    parse_sensex_api_json,
    parse_sensex_csv,
    render_snapshot,
)
from app.services.news.http_client import PoliteHttpClient

OUTPUT = Path(__file__).resolve().parent.parent / "app/services/entity_detection/universe_snapshot.py"


async def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    parser.add_argument("--sensex-csv", type=Path, help="use this SENSEX CSV instead of Wikipedia")
    args = parser.parse_args()

    settings = get_settings()
    configure_logging("WARNING", json_logs=False)
    http = PoliteHttpClient(
        user_agent=settings.news_user_agent, timeout=settings.http_timeout_seconds, max_retries=3
    )
    try:
        nifty50 = parse_nse_csv(await http.get_text(NSE_URLS["NIFTY50"]))
        niftybank = parse_nse_csv(await http.get_text(NSE_URLS["NIFTYBANK"]))
        if args.sensex_csv:
            sensex = parse_sensex_csv(args.sensex_csv.read_text(encoding="utf-8"))
        else:
            sensex = parse_sensex_api_json(await http.get_text(SENSEX_API_URL))
    finally:
        await http.aclose()

    entries = merge_universe(nifty50, niftybank, sensex)
    as_of = datetime.now(UTC).date().isoformat()
    OUTPUT.write_text(render_snapshot(entries, as_of), encoding="utf-8")
    both = [e.symbol for e in entries if len(e.indices) > 1]
    print(f"{len(entries)} unique companies written to {OUTPUT} (as of {as_of})")
    print(f"NIFTY50={len(nifty50)} NIFTYBANK={len(niftybank)} SENSEX={len(sensex)}; in more than one index: {len(both)}")


if __name__ == "__main__":
    asyncio.run(main())
