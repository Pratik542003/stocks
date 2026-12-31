"""Validate stored impact estimates against actual price reactions.

    python -m scripts.run_backtest                          # all horizons, stock estimates, NIFTY 50 benchmark
    python -m scripts.run_backtest --horizons 1d 5d --since 2026-10-01
    python -m scripts.run_backtest --target sector --benchmark NIFTY50
    python -m scripts.run_backtest --reaction-base previous_close

Needs stored estimates (scripts.assess_impact) and prices (scripts.fetch_prices). Reports observed
price reactions after news; it cannot show that the news caused them.
"""

import argparse
import asyncio
import json
from datetime import UTC, datetime

from app.core.config import get_settings
from app.core.logging import configure_logging
from app.database.session import create_engine, create_session_factory, session_scope
from app.services.backtesting.engine import BacktestConfig, BacktestEngine, BacktestError
from app.services.backtesting.windows import ALL_HORIZONS
from app.services.market_data.service import MarketDataService


def _utc(value: str) -> datetime:
    parsed = datetime.fromisoformat(value)
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)


def _fmt(value, spec=".2f") -> str:  # type: ignore[no-untyped-def]
    return "-" if value is None else format(value, spec)


async def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    parser.add_argument("--horizons", nargs="+", choices=ALL_HORIZONS, default=list(ALL_HORIZONS))
    parser.add_argument("--benchmark", choices=["NIFTY50", "SENSEX", "BANKNIFTY"], default="NIFTY50")
    parser.add_argument("--target", choices=["stock", "sector"], default="stock")
    parser.add_argument("--relation", choices=["direct", "sector"])
    parser.add_argument("--since", type=_utc, help="ISO date/time (UTC if no offset)")
    parser.add_argument("--until", type=_utc)
    parser.add_argument("--reaction-base", choices=["open", "previous_close"], default="open")
    parser.add_argument("--latency-minutes", type=int, default=0)
    parser.add_argument("--min-sample", type=int, default=30)
    parser.add_argument("--include-sample", action="store_true", help="include [SAMPLE] fixture news")
    parser.add_argument("--allow-synthetic", action="store_true", help="allow synthetic MARKET_PROVIDER=sample prices")
    parser.add_argument("--groups", nargs="+", default=["overall"],
                        help="overall event_type sentiment direction impact_level relation entry_basis")  # fmt: skip
    parser.add_argument("--json", action="store_true", help="print the run summary as JSON")
    args = parser.parse_args()

    settings = get_settings()
    configure_logging("WARNING", json_logs=False)
    engine = create_engine(settings)
    market = MarketDataService(settings)
    cfg = BacktestConfig(
        horizons=tuple(args.horizons), benchmark=args.benchmark, target=args.target, relation=args.relation,
        since=args.since, until=args.until, include_sample=args.include_sample,
        allow_synthetic=args.allow_synthetic, latency_minutes=args.latency_minutes,
        reaction_base=args.reaction_base, min_sample=args.min_sample,
    )  # fmt: skip
    try:
        async for session in session_scope(create_session_factory(engine)):
            try:
                out = await BacktestEngine(market.calendar).run(
                    session, cfg, provider=market.provider.name,
                    provider_is_synthetic=market.provider.is_synthetic,
                )  # fmt: skip
            except BacktestError as exc:
                print(f"Cannot run: {exc}")
                return
        s = out.summary
        print(f"provider={s['provider']} benchmark={s['benchmark']} target={s['target']} "
              f"assessments={s['assessments']} articles={s['articles']} reaction_base={s['reaction_base']}")  # fmt: skip
        if args.json:
            print(json.dumps(s, indent=2, default=str))
        print(f"{'horizon':8}{'group':28}{'n':>6}{'days':>5}{'ret%':>8}{'bench%':>8}{'abn%':>8}{'acc':>7}"
              f"{'95% CI':>14}{'p':>7}{'FPR':>7}{'chance':>8}  reliability")  # fmt: skip
        for r in out.rows:
            if r["group_type"] not in args.groups:
                continue
            m = r["metrics"]
            ci = m["accuracy_ci95"]
            print(f"{r['horizon']:8}{r['group_type'] + ':' + str(r['group_value'])[:20]:28}{r['sample_size']:>6}"
                  f"{m['news_days']:>5}{_fmt(r['avg_return']):>8}{_fmt(r['avg_benchmark_return']):>8}"
                  f"{_fmt(r['avg_abnormal_return']):>8}{_fmt(r['directional_accuracy']):>7}"
                  f"{(f'[{ci[0]:.2f},{ci[1]:.2f}]' if ci else '-'):>14}{_fmt(m['accuracy_p_value']):>7}"
                  f"{_fmt(r['false_positive_rate']):>7}{_fmt(m.get('chance_false_positive_rate')):>8}  {m['reliability']}")  # fmt: skip
        print("Skipped windows per horizon:", json.dumps(s["skipped"]))
        print("Association, not causation: other news and market moves also drive prices.")
    finally:
        await engine.dispose()


if __name__ == "__main__":
    asyncio.run(main())
