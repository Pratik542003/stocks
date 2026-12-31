"""Fetch and store prices from the configured market-data provider.

    python -m scripts.fetch_prices                          # all stocks + indices, daily bars
    python -m scripts.fetch_prices --tickers RELIANCE TCS   # selected symbols
    python -m scripts.fetch_prices --scope indices sectors  # only indices
    python -m scripts.fetch_prices --interval 15m --days 20 # intraday (Yahoo keeps ~60 days)
    python -m scripts.fetch_prices --status                 # show what is stored, no network

MARKET_PROVIDER=sample loads SYNTHETIC demo prices for offline use (flagged `synthetic`).
"""

import argparse
import asyncio

from app.core.config import get_settings
from app.core.logging import configure_logging
from app.core.timeutils import utc_now
from app.database.session import create_engine, create_session_factory, session_scope
from app.models.enums import PriceInterval
from app.repositories.market import MarketRepository
from app.services.market_data.service import MarketDataService


async def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    parser.add_argument("--scope", nargs="+", choices=["stocks", "indices", "sectors"],
                        default=["stocks", "indices", "sectors"])  # fmt: skip
    parser.add_argument("--tickers", nargs="+", help="limit to these tickers / index symbols")
    parser.add_argument("--interval", choices=[i.value for i in PriceInterval], default="1d")
    parser.add_argument("--days", type=int, help="force a re-fetch of this many days")
    parser.add_argument("--force", action="store_true", help="fetch even when data looks up to date")
    parser.add_argument("--status", action="store_true", help="report stored data and exit")
    args = parser.parse_args()

    settings = get_settings()
    configure_logging("WARNING", json_logs=False)
    engine = create_engine(settings)
    service = MarketDataService(settings)
    interval = PriceInterval(args.interval)
    try:
        async for session in session_scope(create_session_factory(engine)):
            if args.status:
                repo = MarketRepository(session)
                print(f"provider={service.provider.name} market={service.calendar.status(utc_now()).state}")
                for c in await repo.active_companies():
                    latest = await repo.latest_bar("stock", c.id, interval, service.provider.name)
                    st = service.price_status(latest, interval, service.provider.name)
                    n = await repo.count_bars("stock", c.id, interval, service.provider.name)
                    print(f"  {c.ticker:12} {st.status:12} bars={n:5} latest={latest.ts.date() if latest else '-'}")
                return
            report = await service.refresh(
                session, scopes=args.scope, tickers=args.tickers, interval=interval,
                days=args.days, force=args.force,
            )  # fmt: skip
            for r in report.results:
                if r.status in {"no_data", "failed"}:
                    print(f"  {r.symbol:14} {r.status:8} {r.error or ''}")
            print(
                f"provider={report.provider} interval={interval.value} ok={report.count('ok')} "
                f"up_to_date={report.count('up_to_date')} no_data={report.count('no_data')} "
                f"failed={report.count('failed')} bars_changed={report.bars_changed} "
                f"({report.duration_ms / 1000:.1f}s)"
            )
    finally:
        await engine.dispose()


if __name__ == "__main__":
    asyncio.run(main())
