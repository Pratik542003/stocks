from datetime import UTC, date, datetime, timedelta

import pytest
from sqlalchemy import select

from app.core.timeutils import IST, utc_now
from app.database.seed import seed_reference_data
from app.models.analysis import StockImpactAssessment
from app.models.enums import Direction, EventType, ImpactLevel, PriceInterval, TimeHorizon
from app.models.market import IndexPrice, StockPrice
from app.models.news import NewsArticle
from app.repositories.market import MarketRepository
from app.services.backtesting.engine import BacktestConfig, BacktestEngine, BacktestError
from app.services.backtesting.metrics import (
    Observation,
    binomial_two_sided_p,
    summarise,
    wilson_interval,
)
from app.services.backtesting.windows import (
    daily_entry,
    effective_publication,
    grid_start,
    horizon_session,
)
from app.services.market_data.calendar import MarketCalendar

CAL = MarketCalendar()


def ist(y, m, d, hh=0, mm=0) -> datetime:
    return datetime(y, m, d, hh, mm, tzinfo=IST).astimezone(UTC)


class TestWindows:
    def test_date_only_publication_counts_as_end_of_day(self):
        pub = datetime(2026, 3, 17, 0, 0, tzinfo=IST).astimezone(UTC)  # SEBI-style date, stored at midnight
        eff = effective_publication(pub, "date")
        assert eff == ist(2026, 3, 17, 23, 59) + timedelta(seconds=59)
        assert effective_publication(pub, "datetime") == pub

    @pytest.mark.parametrize(
        ("when", "basis", "session", "field"),
        [
            (ist(2026, 3, 17, 8, 0), "next_open", date(2026, 3, 17), "open"),  # before the open
            (ist(2026, 3, 17, 11, 0), "session_close", date(2026, 3, 17), "close"),  # during the session
            (ist(2026, 3, 17, 16, 0), "next_open", date(2026, 3, 18), "open"),  # after the close
            (ist(2026, 3, 14, 12, 0), "next_open", date(2026, 3, 16), "open"),  # Saturday
            (ist(2026, 1, 26, 12, 0), "next_open", date(2026, 1, 27), "open"),  # Republic Day holiday
        ],
    )
    def test_daily_entry(self, when, basis, session, field):
        e = daily_entry(when, CAL)
        assert (e.basis, e.session, e.field) == (basis, session, field)
        assert e.time >= when or basis == "session_close"  # never an earlier price than the news

    def test_horizon_counts_sessions_opening_at_or_after_entry(self):
        monday_open = daily_entry(ist(2026, 3, 15, 12, 0), CAL)  # Sunday -> Monday open
        assert horizon_session(monday_open, 1, CAL) == date(2026, 3, 16)  # the first full session
        assert horizon_session(monday_open, 3, CAL) == date(2026, 3, 18)
        tuesday_close = daily_entry(ist(2026, 3, 17, 11, 0), CAL)
        assert horizon_session(tuesday_close, 1, CAL) == date(2026, 3, 18)  # the NEXT session

    def test_intraday_grid(self):
        start, was_open = grid_start(ist(2026, 3, 17, 10, 7), 15, CAL)
        assert (start, was_open) == (ist(2026, 3, 17, 10, 15), True)
        assert grid_start(ist(2026, 3, 17, 10, 15), 15, CAL) == (ist(2026, 3, 17, 10, 15), True)
        assert grid_start(ist(2026, 3, 17, 8, 0), 15, CAL) == (ist(2026, 3, 17, 9, 15), False)
        assert grid_start(ist(2026, 3, 17, 15, 20), 15, CAL) == (ist(2026, 3, 18, 9, 15), False)
        assert grid_start(ist(2026, 3, 13, 16, 0), 15, CAL) == (ist(2026, 3, 16, 9, 15), False)


def _obs(article, ret, bench=0.0, direction=1, level="High", sigma=1.0, tone=None, day=""):
    return Observation(
        article_id=article, target="X", horizon="1d", basis="next_open", ret=ret, benchmark=bench, sigma=sigma,
        direction=direction, direction_label="Bullish" if direction > 0 else "Bearish", level=level,
        level_rank={"Low": 1, "Moderate": 2, "High": 3}[level], relation="direct", event_type=None, tone=tone,
        news_day=day,
    )


class TestMetrics:
    def test_wilson_and_binomial_known_values(self):
        lo, hi = wilson_interval(5, 10)
        assert (round(lo, 3), round(hi, 3)) == (0.237, 0.763)
        assert binomial_two_sided_p(5, 10) == pytest.approx(1.0)
        assert binomial_two_sided_p(9, 10) == pytest.approx(0.0215, abs=1e-3)
        assert binomial_two_sided_p(0, 0) == 1.0

    def test_accuracy_counts_each_news_day_once(self):
        # Day 1: one article touching 10 stocks, all hits. Day 2: one article, one miss.
        obs = [_obs(1, 2.0, day="d1") for _ in range(10)] + [_obs(2, -2.0, day="d2")]
        s = summarise(obs, sign_of=lambda o: o.direction, sigma_multiple=1, flag_min_rank=2, min_sample=30)
        assert s["directional_accuracy_observations"] == pytest.approx(10 / 11, abs=1e-3)
        assert s["directional_accuracy"] == 0.5  # per news day, not inflated by the 10 copies
        assert s["articles"] == 2 and s["news_days"] == 2 and s["reliability"] == "insufficient"
        assert s["accuracy_p_value"] == 1.0

    def test_articles_published_the_same_day_are_one_unit_of_evidence(self):
        obs = [_obs(1, 2.0, day="d1"), _obs(2, 2.0, day="d1"), _obs(3, -2.0, day="d1")]
        s = summarise(obs, sign_of=lambda o: o.direction, sigma_multiple=1, flag_min_rank=2, min_sample=2)
        assert s["news_days"] == 1 and s["reliability"] == "insufficient"
        assert s["directional_accuracy"] == pytest.approx(2 / 3, abs=1e-3)

    def test_abnormal_return_is_stock_minus_benchmark(self):
        s = summarise([_obs(1, 3.0, bench=2.5)], sign_of=lambda o: o.direction, sigma_multiple=1,
                      flag_min_rank=1, min_sample=1)  # fmt: skip
        assert s["avg_abnormal_return_pct"] == pytest.approx(0.5)
        assert s["directional_accuracy"] == 1.0

    def test_stock_up_but_less_than_market_is_a_miss_for_a_bullish_call(self):
        s = summarise([_obs(1, 1.0, bench=2.0)], sign_of=lambda o: o.direction, sigma_multiple=1,
                      flag_min_rank=1, min_sample=1)  # fmt: skip
        assert s["directional_accuracy"] == 0.0

    def test_neutral_and_mixed_calls_are_not_scored(self):
        s = summarise([_obs(1, 5.0, direction=0)], sign_of=lambda o: o.direction, sigma_multiple=1,
                      flag_min_rank=1, min_sample=1)  # fmt: skip
        assert s["directional_scored"] == 0 and s["directional_accuracy"] is None and s["flagged"] == 0

    def test_false_positive_breakdown(self):
        obs = [
            _obs(1, 3.0),  # moved the predicted way by 3 sigma -> not a false positive
            _obs(2, 0.4),  # moved the right way but under 1 sigma -> no meaningful move
            _obs(3, -2.0),  # opposite and meaningful
            _obs(4, 0.0, level="Low"),  # below the flag level: ignored
            _obs(5, 9.0, sigma=None),  # no pre-news volatility: cannot be judged, ignored
        ]
        s = summarise(obs, sign_of=lambda o: o.direction, sigma_multiple=1, flag_min_rank=2, min_sample=1)
        assert s["flagged"] == 3
        assert s["flagged_outcomes"] == {"predicted_direction_move": 1, "opposite_move": 1, "no_meaningful_move": 1}
        assert s["false_positive_rate"] == pytest.approx(2 / 3, abs=1e-3)

    def test_tone_accuracy_uses_sentiment_sign(self):
        obs = [_obs(1, 2.0, direction=-1, tone="Positive"), _obs(2, -2.0, direction=-1, tone="Positive")]
        s = summarise(obs, sign_of=lambda o: 1 if o.tone == "Positive" else -1, sigma_multiple=1,
                      flag_min_rank=1, min_sample=1)  # fmt: skip
        assert s["directional_accuracy"] == 0.5

    def test_volatility_ignores_everything_after_entry(self):
        from app.services.backtesting.engine import Bar, Series

        days = [d for d in SESSIONS if d < date(2026, 3, 16)][-40:]
        calm = Series(daily={d: Bar(None, 100 + (i % 3) * 0.2) for i, d in enumerate(days)}).finish()
        s1 = calm.daily_sigma(date(2026, 3, 16), False, 60, 20)
        wild = Series(daily={**calm.daily, date(2026, 3, 16): Bar(None, 150), date(2026, 3, 17): Bar(None, 40)}).finish()
        assert s1 is not None and wild.daily_sigma(date(2026, 3, 16), False, 60, 20) == s1  # entry-day and later bars excluded
        assert wild.daily_sigma(date(2026, 3, 16), True, 60, 20) != s1  # inclusive adds the entry day's close
        assert Series(daily={days[0]: Bar(None, 100)}).finish().daily_sigma(date(2026, 3, 16), False, 60, 20) is None


# --- engine on a constructed price world ---------------------------------------------------

SESSIONS = CAL.sessions_between(date(2026, 1, 2), date(2026, 5, 15))


def _world(overrides: dict[date, tuple[float, float]]) -> dict[date, tuple[float, float]]:
    """Daily (open, close) for every session: small deterministic noise, plus explicit overrides."""
    out, prev = {}, 100.0
    for i, d in enumerate(SESSIONS):
        if d in overrides:
            o, c = overrides[d]
        else:
            o, c = prev, prev * (1 + ((i * 7) % 5 - 2) * 0.002)
        out[d] = (o, c)
        prev = c
    return out


STOCK = {date(2026, 3, 16): (100, 103), date(2026, 3, 17): (103, 110), date(2026, 3, 18): (110, 111),
         date(2026, 3, 19): (111, 112), date(2026, 3, 20): (112, 113)}  # fmt: skip
BENCH = {date(2026, 3, 16): (100, 101), date(2026, 3, 17): (101, 101), date(2026, 3, 18): (101, 102),
         date(2026, 3, 19): (102, 102), date(2026, 3, 20): (102, 103)}  # fmt: skip


async def _add_daily(session, *, company_id=None, index_id=None, bars, final_until=None):
    for d, (o, c) in bars.items():
        common = dict(ts=CAL.bar_start_for_day(d), interval=PriceInterval.DAY_1, open=o, high=max(o, c), low=min(o, c),
                      close=c, adj_close=c, volume=1000, provider="fake", is_delayed=True,
                      is_final=final_until is None or d <= final_until, fetched_at=utc_now())  # fmt: skip
        session.add(StockPrice(company_id=company_id, **common) if company_id else IndexPrice(index_id=index_id, **common))


async def _add_intraday(session, *, company_id=None, index_id=None, day, bars):
    """bars: list of (minutes after 09:15, open, close) for 15-minute bars."""
    base = CAL.session_bounds(day).open_utc
    for minutes, o, c in bars:
        common = dict(ts=base + timedelta(minutes=minutes), interval=PriceInterval.MIN_15, open=o, high=max(o, c),
                      low=min(o, c), close=c, adj_close=c, volume=100, provider="fake", is_delayed=True,
                      is_final=True, fetched_at=utc_now())  # fmt: skip
        session.add(StockPrice(company_id=company_id, **common) if company_id else IndexPrice(index_id=index_id, **common))


async def _setup(session, *, stock=STOCK, bench=BENCH, final_until=None):
    await seed_reference_data(session)
    repo = MarketRepository(session)
    company = next(c for c in await repo.active_companies() if c.ticker == "RELIANCE")
    index = await repo.get_index("NIFTY50")
    await _add_daily(session, company_id=company.id, bars=_world(stock), final_until=final_until)
    await _add_daily(session, index_id=index.id, bars=_world(bench), final_until=final_until)
    await session.commit()
    return company


async def _article(session, company, published_at, *, direction=Direction.BULLISH, level=ImpactLevel.HIGH,
                   precision=None, sample=False, tag="a", event=EventType.ORDER_WIN):  # fmt: skip
    from sqlalchemy import select

    from app.models.news import NewsSource

    source = (await session.scalars(select(NewsSource).where(NewsSource.slug == "rbi"))).one()
    article = NewsArticle(
        source_id=source.id, title=f"Headline {tag}", url=f"https://example.com/{tag}", url_hash=f"u{tag}",
        title_hash=f"t{tag}", published_at=published_at, fetched_at=utc_now(), is_sample=sample,
        raw_metadata={"published_at_precision": precision} if precision else {},
    )  # fmt: skip
    session.add(article)
    await session.flush()
    session.add(
        StockImpactAssessment(
            article_id=article.id, company_id=company.id, direction=direction, impact_level=level,
            confidence=0.6, time_horizon=TimeHorizon.DAYS_1_3, reasoning="test", event_type=event,
            relation="direct", severity_score=0.5, evidence=[],
        )
    )  # fmt: skip
    await session.commit()
    return article


def _cfg(**kw) -> BacktestConfig:
    kw.setdefault("horizons", ("1d", "3d"))
    return BacktestConfig(**kw)


async def _run(session, cfg, provider="fake", synthetic=False):
    return await BacktestEngine().run(session, cfg, provider=provider, provider_is_synthetic=synthetic)


def _row(out, horizon, group="overall", value="all"):
    return next(r for r in out.rows if (r["horizon"], r["group_type"], r["group_value"]) == (horizon, group, value))


class TestEngine:
    async def test_overnight_news_enters_at_next_open(self, client, session):
        assert all(CAL.is_session(d) for d in STOCK)
        company = await _setup(session)
        await _article(session, company, ist(2026, 3, 15, 12, 0))  # Sunday
        out = await _run(session, _cfg())
        one, three = _row(out, "1d"), _row(out, "3d")
        assert one["avg_return"] == pytest.approx(3.0, abs=1e-3)  # 100 -> 103 on Monday
        assert one["avg_benchmark_return"] == pytest.approx(1.0, abs=1e-3)
        assert one["avg_abnormal_return"] == pytest.approx(2.0, abs=1e-3)
        assert three["avg_return"] == pytest.approx(11.0, abs=1e-3)  # Monday open to Wednesday close
        assert one["directional_accuracy"] == 1.0 and one["metrics"]["reliability"] == "insufficient"

    async def test_in_session_news_does_not_count_the_move_that_preceded_it(self, client, session):
        company = await _setup(session)
        # Published Tuesday 11:00; the stock rallied 103 -> 110 that day, possibly before the news.
        await _article(session, company, ist(2026, 3, 17, 11, 0))
        out = await _run(session, _cfg(horizons=("1d",)))
        row = _row(out, "1d")
        assert row["avg_return"] == pytest.approx((111 / 110 - 1) * 100, abs=1e-3)  # Tuesday close -> Wednesday close
        assert _row(out, "1d", "entry_basis", "session_close")["sample_size"] == 1

    async def test_previous_close_base_includes_the_overnight_gap(self, client, session):
        company = await _setup(session, stock={**STOCK, date(2026, 3, 16): (105, 106)})
        await _article(session, company, ist(2026, 3, 15, 12, 0))
        gap = await _run(session, _cfg(horizons=("1d",), reaction_base="previous_close"))
        tradeable = await _run(session, _cfg(horizons=("1d",)))
        assert _row(tradeable, "1d")["avg_return"] == pytest.approx((106 / 105 - 1) * 100, abs=1e-3)
        prev_close = _world({**STOCK, date(2026, 3, 16): (105, 106)})[date(2026, 3, 13)][1]
        assert _row(gap, "1d")["avg_return"] == pytest.approx((106 / prev_close - 1) * 100, abs=1e-3)

    async def test_date_only_publication_is_treated_as_end_of_day(self, client, session):
        company = await _setup(session)
        # "2026-03-17" with no time of day: must not be allowed to use Tuesday's prices.
        await _article(session, company, ist(2026, 3, 17, 0, 0), precision="date")
        out = await _run(session, _cfg(horizons=("1d",)))
        assert _row(out, "1d")["avg_return"] == pytest.approx((111 / 110 - 1) * 100, abs=1e-3)  # Wed open 110 -> close 111
        assert _row(out, "1d", "entry_basis", "next_open")["sample_size"] == 1

    async def test_unfinished_bars_never_feed_a_result(self, client, session):
        company = await _setup(session, final_until=date(2026, 3, 17))  # Mar 18 onwards still "forming"
        await _article(session, company, ist(2026, 3, 17, 11, 0))
        out = await _run(session, _cfg(horizons=("1d",)))
        assert out.rows == [] and out.summary["skipped"]["1d"] == {"horizon_not_elapsed": 1}

    async def test_future_price_changes_do_not_alter_earlier_horizons(self, client, session):
        company = await _setup(session)
        await _article(session, company, ist(2026, 3, 15, 12, 0))
        before = await _run(session, _cfg(horizons=("1d", "3d")))
        for model in (StockPrice, IndexPrice):
            rows = (await session.scalars(select(model).where(model.ts > CAL.bar_start_for_day(date(2026, 3, 18))))).all()
            for r in rows:
                r.close, r.open = r.close * 3, r.open * 3
        await session.commit()
        after = await _run(session, _cfg(horizons=("1d", "3d")))
        for h in ("1d", "3d"):
            assert _row(before, h)["avg_return"] == _row(after, h)["avg_return"]

    async def test_sample_news_and_synthetic_prices_are_refused_by_default(self, client, session):
        company = await _setup(session)
        await _article(session, company, ist(2026, 3, 15, 12, 0), sample=True)
        assert (await _run(session, _cfg())).rows == []  # sample fixtures are excluded
        with_sample = await _run(session, _cfg(include_sample=True, horizons=("1d",)))
        assert _row(with_sample, "1d")["sample_size"] == 1
        with pytest.raises(BacktestError, match="synthetic"):
            await _run(session, _cfg(), provider="sample", synthetic=True)

    async def test_duplicate_coverage_counts_once(self, client, session):
        company = await _setup(session)
        first = await _article(session, company, ist(2026, 3, 15, 12, 0), tag="a")
        dup = await _article(session, company, ist(2026, 3, 15, 13, 0), tag="b")
        dup.duplicate_of_id = first.id
        await session.commit()
        assert _row(await _run(session, _cfg(horizons=("1d",))), "1d")["sample_size"] == 1

    async def test_bearish_call_scored_against_abnormal_return(self, client, session):
        company = await _setup(session)
        await _article(session, company, ist(2026, 3, 15, 12, 0), direction=Direction.BEARISH)
        row = _row(await _run(session, _cfg(horizons=("1d",))), "1d")
        assert row["directional_accuracy"] == 0.0  # stock beat the market; the bearish call missed
        assert _row(await _run(session, _cfg(horizons=("1d",))), "1d", "direction", "Bearish")["sample_size"] == 1

    async def test_no_benchmark_prices_is_a_clear_error(self, client, session):
        await seed_reference_data(session)
        repo = MarketRepository(session)
        company = next(c for c in await repo.active_companies() if c.ticker == "RELIANCE")
        await session.commit()
        await _article(session, company, ist(2026, 3, 15, 12, 0))
        with pytest.raises(BacktestError, match="benchmark"):
            await _run(session, _cfg())

    async def test_intraday_horizons_use_the_first_bar_after_publication(self, client, session):
        company = await _setup(session)
        index = await MarketRepository(session).get_index("NIFTY50")
        day = date(2026, 3, 17)
        # Bars start 09:15 + minutes. Published 10:07 -> entry bar is the one starting 10:15 (60 min in).
        stock_bars = [(m, 100 + i, 100 + i + 1) for i, m in enumerate(range(0, 375, 15))]
        bench_bars = [(m, 200, 200) for m in range(0, 375, 15)]
        await _add_intraday(session, company_id=company.id, day=day, bars=stock_bars)
        await _add_intraday(session, index_id=index.id, day=day, bars=bench_bars)
        await session.commit()
        await _article(session, company, ist(2026, 3, 17, 10, 7))
        out = await _run(session, _cfg(horizons=("15m", "1h", "1d")))
        entry_open = 100 + 4  # the bar at minute 60 is the 5th bar (index 4)
        assert _row(out, "15m")["avg_return"] == pytest.approx((105 / entry_open - 1) * 100, abs=1e-3)
        assert _row(out, "1h")["avg_return"] == pytest.approx((108 / entry_open - 1) * 100, abs=1e-3)  # close of bar index 7
        assert _row(out, "1d", "entry_basis", "intraday")["sample_size"] == 1
        # With an intraday entry the day horizon starts at that bar's open, not the daily close.
        assert _row(out, "1d")["avg_return"] == pytest.approx((111 / entry_open - 1) * 100, abs=1e-3)

    async def test_intraday_without_bars_is_skipped_not_estimated(self, client, session):
        company = await _setup(session)
        await _article(session, company, ist(2026, 3, 17, 10, 7))
        out = await _run(session, _cfg(horizons=("15m", "1h", "1d")))
        assert out.summary["skipped"]["15m"] == {"intraday_unavailable": 1}
        assert out.summary["skipped"]["1h"] == {"intraday_unavailable": 1}
        assert _row(out, "1d")["sample_size"] == 1  # the daily fallback still works

    async def test_one_hour_window_cannot_run_past_the_close(self, client, session):
        company = await _setup(session)
        index = await MarketRepository(session).get_index("NIFTY50")
        day = date(2026, 3, 17)
        bars = [(m, 100, 101) for m in range(0, 375, 15)]
        await _add_intraday(session, company_id=company.id, day=day, bars=bars)
        await _add_intraday(session, index_id=index.id, day=day, bars=bars)
        await session.commit()
        await _article(session, company, ist(2026, 3, 17, 14, 50))  # entry 15:00; 15:45 is after the close
        out = await _run(session, _cfg(horizons=("15m", "1h")))
        assert out.summary["skipped"]["1h"] == {"intraday_unavailable": 1}
        assert _row(out, "15m")["sample_size"] == 1


class TestBacktestApi:
    async def _auth(self, admin_token):
        return {"Authorization": f"Bearer {admin_token}"}

    async def test_run_requires_superuser_and_validates_input(self, client, session, admin_token):
        assert (await client.post("/api/v1/backtest/run", json={})).status_code == 401
        headers = await self._auth(admin_token)
        assert (await client.post("/api/v1/backtest/run", json={"horizons": ["2d"]}, headers=headers)).status_code == 422

    async def test_results_before_any_run(self, client):
        body = (await client.get("/api/v1/backtest/results")).json()
        assert body["run"] is None and body["results"] == []
        assert (await client.get("/api/v1/backtest/results?run_id=nope")).status_code == 404

    async def test_run_and_read_results(self, client, session, admin_token):
        from app.services.market_data.service import MarketDataService
        from tests.test_market_data import FakeProvider

        company = await _setup(session)
        await _article(session, company, ist(2026, 3, 15, 12, 0))
        client.app.state.market_service = MarketDataService(client.app.state.settings, provider=FakeProvider())
        client.app.state.backtest_service.market = client.app.state.market_service
        client.app.state.backtest_service.engine = BacktestEngine()
        # the stored bars were written under provider "fake", matching FakeProvider.name
        headers = await self._auth(admin_token)
        r = await client.post("/api/v1/backtest/run", json={"horizons": ["1d"], "wait": True}, headers=headers)
        assert r.status_code == 200 and r.json()["status"] == "completed", r.text
        run_id = r.json()["id"]
        assert r.json()["summary"]["observations"] == {"1d": 1}
        body = (await client.get(f"/api/v1/backtest/results?run_id={run_id}&group_type=overall")).json()
        assert body["run"]["id"] == run_id and len(body["results"]) == 1
        row = body["results"][0]
        assert row["horizon"] == "1d" and row["avg_abnormal_return"] == pytest.approx(2.0, abs=1e-3)
        assert row["metrics"]["reliability"] == "insufficient"
        assert "causation" in body["run"]["disclaimer"]
        latest = (await client.get("/api/v1/backtest/results")).json()
        assert latest["run"]["id"] == run_id
        assert (await client.get("/api/v1/backtest/runs")).json()[0]["id"] == run_id

    async def test_failed_run_reports_why(self, client, session, admin_token):
        await seed_reference_data(session)
        await session.commit()
        headers = await self._auth(admin_token)
        # No estimates at all: completes with an explanatory note rather than failing
        r = await client.post("/api/v1/backtest/run", json={"wait": True}, headers=headers)
        assert r.json()["status"] == "completed" and "No stored impact estimates" in r.json()["summary"]["note"]
        # Synthetic prices are refused
        from app.services.market_data.providers import SampleProvider

        client.app.state.market_service.provider = SampleProvider()
        company = next(c for c in await MarketRepository(session).active_companies() if c.ticker == "TCS")
        await _article(session, company, utc_now() - timedelta(days=3))
        r = await client.post("/api/v1/backtest/run", json={"wait": True}, headers=headers)
        assert r.json()["status"] == "failed" and "synthetic" in r.json()["error_message"]
