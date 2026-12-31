"""Opt-in checks against the real Yahoo Finance endpoint: RUN_LIVE_TESTS=1 pytest tests/test_market_live.py"""

import os
from datetime import timedelta

import pytest

from app.core.timeutils import IST, utc_now
from app.models.enums import PriceInterval
from app.services.market_data.providers import YahooProvider

pytestmark = pytest.mark.skipif(os.getenv("RUN_LIVE_TESTS") != "1", reason="set RUN_LIVE_TESTS=1 to hit Yahoo")


@pytest.mark.parametrize("symbol", ["RELIANCE.NS", "^NSEI", "^CNXIT"])
async def test_daily_bars_are_well_formed(symbol):
    today = utc_now().astimezone(IST).date()
    bars = await YahooProvider().fetch(symbol, PriceInterval.DAY_1, today - timedelta(days=20), today)
    assert len(bars) >= 8
    assert [b.ts for b in bars] == sorted({b.ts for b in bars})
    assert all(b.close > 0 and b.ts.tzinfo is not None for b in bars)
    assert all(b.ts.astimezone(IST).hour == 9 and b.ts.astimezone(IST).minute == 15 for b in bars)


async def test_unknown_symbol_yields_no_bars_not_an_error():
    today = utc_now().astimezone(IST).date()
    assert await YahooProvider().fetch("NOSUCHSYMBOL123.NS", PriceInterval.DAY_1, today - timedelta(days=10), today) == []
