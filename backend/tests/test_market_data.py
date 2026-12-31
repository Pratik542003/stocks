from datetime import UTC, date, datetime, timedelta

import pytest
from sqlalchemy import func, select

from app.core.timeutils import IST, utc_now
from app.database.seed import seed_reference_data
from app.models.enums import PriceInterval
from app.models.market import StockPrice
from app.repositories.market import MarketRepository
from app.services.market_data import service as service_module
from app.services.market_data.calendar import MarketCalendar
from app.services.market_data.providers import PriceBar, ProviderError, SampleProvider
from app.services.market_data.service import MarketDataService
from tests.conftest import make_settings

CAL = MarketCalendar()
FAST = dict(market_request_delay_seconds=0, market_retry_backoff_seconds=0, market_max_retries=2)


class FakeProvider:
    """Test double: deterministic closes derived from the date, with scripted failures."""

    name = "fake"
    is_delayed = True
    is_synthetic = False

    def __init__(self, *, fail_symbols=(), flaky=None, empty=(), extra_bars=()):
        self.fail_symbols, self.empty = set(fail_symbols), set(empty)
        self.flaky = dict(flaky or {})  # symbol -> number of failures before success
        self.extra_bars = list(extra_bars)
        self.calls: list[tuple[str, date, date]] = []

    async def fetch(self, symbol, interval, start, end):
        self.calls.append((symbol, start, end))
        if symbol in self.fail_symbols:
            raise ProviderError("boom")
        if self.flaky.get(symbol):
            self.flaky[symbol] -= 1
            raise ProviderError("temporary")
        if symbol in self.empty or interval is not PriceInterval.DAY_1:
            return []
        bars = []
        for d in CAL.sessions_between(start, end):
            close = 100 + (d.toordinal() % 50) + len(symbol)
            bars.append(PriceBar(CAL.bar_start_for_day(d), close - 1, close + 2, close - 2, close, close, 1000))
        return bars + self.extra_bars


def _settle_end() -> date:
    return CAL.last_completed_session(utc_now(), timedelta(minutes=30))


async def _service(client, provider, **overrides) -> MarketDataService:
    svc = MarketDataService(make_settings(**FAST, **overrides), provider=provider)
    client.app.state.market_service = svc
    return svc


class TestFinalityAndStatus:
    def setup_method(self):
        self.svc = MarketDataService(make_settings(), provider=SampleProvider())

    def test_daily_bar_is_final_only_after_close_plus_delay(self):
        ts = CAL.bar_start_for_day(date(2026, 3, 10))
        close = datetime(2026, 3, 10, 15, 30, tzinfo=IST)
        assert not self.svc.is_final(ts, PriceInterval.DAY_1, close)
        assert not self.svc.is_final(ts, PriceInterval.DAY_1, close + timedelta(minutes=14))
        assert self.svc.is_final(ts, PriceInterval.DAY_1, close + timedelta(minutes=15))

    def test_intraday_bar_is_final_after_its_period_and_delay(self):
        ts = datetime(2026, 3, 10, 10, 0, tzinfo=IST).astimezone(UTC)
        assert not self.svc.is_final(ts, PriceInterval.MIN_15, ts + timedelta(minutes=29))
        assert self.svc.is_final(ts, PriceInterval.MIN_15, ts + timedelta(minutes=30))

    def test_price_status_labels(self):
        class Row:
            def __init__(self, d):
                self.ts = CAL.bar_start_for_day(d)

        after_close = datetime(2026, 3, 10, 18, 0, tzinfo=IST)  # Tuesday evening
        assert self.svc.price_status(None, PriceInterval.DAY_1, "yahoo", after_close).status == "unavailable"
        assert self.svc.price_status(Row(date(2026, 3, 10)), PriceInterval.DAY_1, "yahoo", after_close).status == "delayed"
        stale = self.svc.price_status(Row(date(2026, 3, 6)), PriceInterval.DAY_1, "yahoo", after_close)
        assert stale.status == "stale" and "2026-03-10" in stale.note
        assert self.svc.price_status(Row(date(2026, 3, 10)), PriceInterval.DAY_1, "sample", after_close).status == "synthetic"

    def test_weekend_does_not_make_friday_data_stale(self):
        class Row:
            ts = CAL.bar_start_for_day(date(2026, 3, 13))  # Friday

        sunday = datetime(2026, 3, 15, 12, 0, tzinfo=IST)
        assert self.svc.price_status(Row(), PriceInterval.DAY_1, "yahoo", sunday).status == "delayed"


class TestRefresh:
    async def test_stores_bars_with_pct_change_and_is_idempotent(self, client, session):
        await seed_reference_data(session)
        provider = FakeProvider()
        svc = await _service(client, provider)
        first = await svc.refresh(session, scopes=["stocks"], tickers=["RELIANCE"], days=30)
        await session.commit()
        assert first.count("ok") == 1 and first.bars_changed > 10

        again = await svc.refresh(session, scopes=["stocks"], tickers=["RELIANCE"], days=30)
        assert again.bars_changed == 0  # identical data changes nothing

        repo = MarketRepository(session)
        company = next(c for c in await repo.active_companies() if c.ticker == "RELIANCE")
        bars = await repo.bars("stock", company.id, PriceInterval.DAY_1, "fake")
        assert bars[0].pct_change is None  # nothing earlier to compare with
        assert bars[1].pct_change == pytest.approx((bars[1].close / bars[0].close - 1) * 100, abs=1e-3)
        assert all(b.is_final for b in bars)

    async def test_incremental_refresh_continues_the_series(self, client, session):
        await seed_reference_data(session)
        provider = FakeProvider()
        svc = await _service(client, provider)
        await svc.refresh(session, scopes=["stocks"], tickers=["TCS"], days=60)
        provider.calls.clear()
        await svc.refresh(session, scopes=["stocks"], tickers=["TCS"], force=True)
        _, start, _ = provider.calls[0]
        assert start >= utc_now().astimezone(IST).date() - timedelta(days=15)  # overlap only, not full history
        repo = MarketRepository(session)
        company = next(c for c in await repo.active_companies() if c.ticker == "TCS")
        count = await session.scalar(
            select(func.count()).select_from(StockPrice).where(StockPrice.company_id == company.id)
        )
        assert count == len(set(CAL.sessions_between(
            utc_now().astimezone(IST).date() - timedelta(days=60), utc_now().astimezone(IST).date())))  # fmt: skip

    async def test_failures_are_isolated_retried_and_reported(self, client, session):
        await seed_reference_data(session)
        provider = FakeProvider(fail_symbols={"INFY.NS"}, flaky={"TCS.NS": 2}, empty={"ITC.NS"})
        svc = await _service(client, provider)
        report = await svc.refresh(session, scopes=["stocks"], tickers=["TCS", "INFY", "ITC", "SBIN"], days=10)
        by = {r.symbol: r for r in report.results}
        assert by["TCS"].status == "ok"  # recovered after two retries
        assert by["INFY"].status == "failed" and "boom" in by["INFY"].error
        assert by["ITC"].status == "no_data"
        assert by["SBIN"].status == "ok"
        assert sum(1 for c in provider.calls if c[0] == "INFY.NS") == 3  # first try + 2 retries

    async def test_unfinished_bars_are_marked_partial_and_later_finalised(self, client, session, monkeypatch):
        await seed_reference_data(session)
        tomorrow = utc_now().astimezone(IST).date() + timedelta(days=1)
        while not CAL.is_session(tomorrow):
            tomorrow += timedelta(days=1)
        future = PriceBar(CAL.bar_start_for_day(tomorrow), 1, 2, 1, 1.5, 1.5, 10)
        svc = await _service(client, FakeProvider(extra_bars=[future]))
        await svc.refresh(session, scopes=["stocks"], tickers=["SBIN"], days=10)
        repo = MarketRepository(session)
        company = next(c for c in await repo.active_companies() if c.ticker == "SBIN")
        assert (await repo.latest_bar("stock", company.id, PriceInterval.DAY_1, "fake")).is_final is False
        visible = await repo.bars("stock", company.id, PriceInterval.DAY_1, "fake")
        assert all(b.is_final for b in visible)  # default reads never include partial bars

        # Once the session is over the same bar is overwritten and becomes final.
        later = CAL.session_bounds(tomorrow).close_utc + timedelta(hours=1)
        monkeypatch.setattr(service_module, "utc_now", lambda: later)
        await svc.refresh(session, scopes=["stocks"], tickers=["SBIN"], force=True)
        assert (await repo.latest_bar("stock", company.id, PriceInterval.DAY_1, "fake")).is_final is True

    async def test_bad_rows_dropped_and_index_zero_volume_blanked(self, client, session):
        await seed_reference_data(session)
        d = _settle_end()
        ts = CAL.bar_start_for_day(d)
        bad = [PriceBar(ts, 1, 2, 1, 0.0, None, None),  # non-positive close
               PriceBar(ts - timedelta(days=1), 1, 1, 5, 3, 3, 1)]  # high below low  # fmt: skip

        class P(FakeProvider):
            async def fetch(self, symbol, interval, start, end):
                return [PriceBar(ts, 100, 101, 99, 100.5, 100.5, 0), *bad]

        svc = await _service(client, P())
        report = await svc.refresh(session, scopes=["indices"], tickers=["NIFTY50"], days=5)
        assert report.count("ok") == 1
        repo = MarketRepository(session)
        index = await repo.get_index("NIFTY50")
        rows = await repo.bars("index", index.id, PriceInterval.DAY_1, "fake")
        assert len(rows) == 1 and rows[0].volume is None

    async def test_zero_volume_stock_bars_are_provider_filler_and_dropped(self, client, session):
        await seed_reference_data(session)
        d = _settle_end()
        real = PriceBar(CAL.bar_start_for_day(d), 100, 101, 99, 100.5, 100.5, 5000)
        filler = PriceBar(CAL.bar_start_for_day(d - timedelta(days=7)), 100, 100, 100, 100, 100, 0)

        class P(FakeProvider):
            async def fetch(self, symbol, interval, start, end):
                return [real, filler]

        svc = await _service(client, P())
        report = await svc.refresh(session, scopes=["stocks"], tickers=["TCS"], days=20)
        assert report.results[0].bars_changed == 1

    async def test_company_without_provider_symbol_is_reported_not_guessed(self, client, session):
        await seed_reference_data(session)
        repo = MarketRepository(session)
        company = next(c for c in await repo.active_companies() if c.ticker == "ITC")
        company.provider_symbol = None
        await session.flush()
        svc = await _service(client, FakeProvider())
        report = await svc.refresh(session, scopes=["stocks"], tickers=["ITC"], days=5)
        assert report.results[0].status == "no_data"

    async def test_scopes_select_symbols(self, client, session):
        await seed_reference_data(session)
        svc = await _service(client, FakeProvider())
        report = await svc.refresh(session, scopes=["sectors"], days=5)
        symbols = {r.symbol for r in report.results}
        assert "NIFTYIT" in symbols and "BANKNIFTY" in symbols and "NIFTY50" not in symbols
        report = await svc.refresh(session, scopes=["indices"], days=5)
        assert {r.symbol for r in report.results} == {"NIFTY50", "SENSEX", "BANKNIFTY"}


class TestQualityWarnings:
    @staticmethod
    def _row(d, pct=0.5):
        from types import SimpleNamespace

        return SimpleNamespace(ts=CAL.bar_start_for_day(d), pct_change=pct)

    def test_reports_missing_sessions_extreme_moves_and_closed_day_bars(self):
        from app.services.market_data.views import quality_warnings

        rows = [self._row(date(2026, 3, 9)), self._row(date(2026, 3, 11), -35.0),  # 10th missing
                self._row(date(2026, 3, 12)), self._row(date(2026, 3, 13)),
                self._row(date(2026, 3, 14))]  # a Saturday  # fmt: skip
        text = " | ".join(quality_warnings(rows, PriceInterval.DAY_1, CAL))
        assert "1 trading session(s) have no bar (2026-03-10" in text
        assert "-35.0% on 2026-03-11" in text and "corporate action" in text
        assert "closed (2026-03-14)" in text

    def test_clean_series_has_no_warnings_and_intraday_is_skipped(self):
        from app.services.market_data.views import quality_warnings

        rows = [self._row(date(2026, 3, 9)), self._row(date(2026, 3, 10)), self._row(date(2026, 3, 11))]
        assert quality_warnings(rows, PriceInterval.DAY_1, CAL) == []
        assert quality_warnings(rows, PriceInterval.MIN_15, CAL) == []


class TestSampleProvider:
    async def test_is_deterministic_and_daily_only(self):
        p = SampleProvider()
        a = await p.fetch("TCS.NS", PriceInterval.DAY_1, date(2026, 1, 5), date(2026, 2, 5))
        b = await p.fetch("TCS.NS", PriceInterval.DAY_1, date(2026, 1, 20), date(2026, 2, 5))
        assert a and {x.ts: x.close for x in b}.items() <= {x.ts: x.close for x in a}.items()
        assert await p.fetch("TCS.NS", PriceInterval.MIN_15, date(2026, 1, 5), date(2026, 2, 5)) == []


class TestMarketApi:
    async def _load(self, client, session, **provider_kwargs):
        await seed_reference_data(session)
        await session.commit()
        svc = await _service(client, FakeProvider(**provider_kwargs))
        await svc.refresh(session, days=400)
        await session.commit()

    async def test_prices_unavailable_before_any_refresh(self, client, session):
        await seed_reference_data(session)
        await session.commit()
        r = await client.get("/api/v1/stocks/RELIANCE/prices")
        body = r.json()
        assert r.status_code == 200 and body["count"] == 0
        assert body["data"]["status"] == "unavailable" and body["data"]["kind"] == "observed"
        assert body["performance"]["last_close"] is None

    async def test_unknown_ticker_404(self, client, session):
        await seed_reference_data(session)
        await session.commit()
        assert (await client.get("/api/v1/stocks/NOSUCH/prices")).status_code == 404

    async def test_prices_after_refresh(self, client, session):
        await self._load(client, session)
        body = (await client.get("/api/v1/stocks/RELIANCE/prices?days=60")).json()
        assert body["data"]["status"] in {"delayed", "stale"} and body["data"]["is_delayed"] is True
        assert body["data"]["is_synthetic"] is False
        times = [b["ts"] for b in body["bars"]]
        assert times == sorted(times) and times[0].endswith("Z")
        assert body["bars"][-1]["adj_close"] is not None
        assert body["performance"]["returns_pct"]["1m"] is not None
        assert "delayed" in body["disclaimer"]
        limited = (await client.get("/api/v1/stocks/RELIANCE/prices?limit=3")).json()
        assert limited["count"] == 3 and limited["bars"][-1]["ts"] == body["bars"][-1]["ts"]
        intraday = (await client.get("/api/v1/stocks/RELIANCE/prices?interval=15m")).json()
        assert intraday["count"] == 0 and intraday["performance"] is None

    async def test_overview(self, client, session):
        await self._load(client, session)
        body = (await client.get("/api/v1/market/overview")).json()
        assert {b["symbol"] for b in body["benchmarks"]} == {"NIFTY50", "SENSEX", "BANKNIFTY"}
        assert any(s["symbol"] == "NIFTYIT" and s["sector"] == "IT" for s in body["sectors"])
        nifty = next(b for b in body["benchmarks"] if b["symbol"] == "NIFTY50")
        assert nifty["change_pct"] is not None and nifty["returns_pct"]["1d"] is not None
        breadth = body["breadth"]
        assert breadth["with_data"] == breadth["advancers"] + breadth["decliners"] + breadth["unchanged"] == 59
        assert body["market"]["state"] in {"open", "pre_open", "closed"}

    async def test_overview_without_data_is_empty_not_invented(self, client, session):
        await seed_reference_data(session)
        await session.commit()
        body = (await client.get("/api/v1/market/overview")).json()
        assert body["breadth"]["with_data"] == 0 and body["top_gainers"] == []
        assert all(b["last_close"] is None and b["data"]["status"] == "unavailable" for b in body["benchmarks"])

    async def test_refresh_requires_superuser(self, client, session, admin_token):
        await seed_reference_data(session)
        await session.commit()
        assert (await client.post("/api/v1/market/refresh", json={})).status_code == 401
        await _service(client, FakeProvider(empty={"TCS.NS"}))
        r = await client.post(
            "/api/v1/market/refresh",
            json={"scopes": ["stocks"], "tickers": ["TCS", "INFY"], "days": 20},
            headers={"Authorization": f"Bearer {admin_token}"},
        )
        body = r.json()
        assert r.status_code == 200 and body["ok"] == 1 and body["no_data"] == 1 and body["provider"] == "fake"
        assert {x["symbol"]: x["status"] for x in body["results"]} == {"TCS": "no_data", "INFY": "ok"}

    async def test_sample_provider_data_is_flagged_synthetic(self, make_client):
        client = await make_client(market_provider="sample")
        async with client.app.state.session_factory() as session:
            await seed_reference_data(session)
            await session.commit()
            await client.app.state.market_service.refresh(session, scopes=["stocks"], tickers=["TCS"], days=30)
            await session.commit()
        body = (await client.get("/api/v1/stocks/TCS/prices")).json()
        assert body["count"] > 0
        assert body["data"]["status"] == "synthetic" and body["data"]["is_synthetic"] is True
        assert body["data"]["provider"] == "sample"

    async def test_market_status_and_sentiment(self, client, session):
        await seed_reference_data(session)
        await session.commit()
        status = (await client.get("/api/v1/market/status")).json()
        assert status["state"] in {"open", "pre_open", "closed"} and status["next_open"].endswith("Z")
        sent = (await client.get("/api/v1/market/sentiment")).json()
        assert sent["subject_type"] == "market" and sent["article_count"] == 0
        assert sent["weighted_avg_sentiment_score"] is None

    async def test_market_sentiment_excludes_sample_fixtures_by_default(self, client, session):
        from tests.test_impact_service import _pipeline

        await _pipeline(client, session)
        hidden = (await client.get("/api/v1/market/sentiment?days=365")).json()
        assert hidden["article_count"] == 0
        shown = (await client.get("/api/v1/market/sentiment?days=365&include_sample=true")).json()
        assert shown["article_count"] > 0
        assert -100 <= shown["weighted_avg_sentiment_score"] <= 100
        assert sum(shown["label_counts"].values()) == shown["article_count"]
