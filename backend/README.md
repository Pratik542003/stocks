# Indian Stock Market Intelligence – Backend

AI-powered news, sentiment and market-impact analysis for Indian equities.
**Done so far: Phase 1 (FastAPI, database, auth, migrations) and Phase 2 (news fetching and deduplication).**

> Sentiment and impact figures are model-based estimates for research and education. They are not guaranteed outcomes and not investment advice.

## Roadmap

| Phase | Scope | Status |
|---|---|---|
| 1 | FastAPI setup and database | ✅ |
| 2 | News fetching and deduplication | ✅ |
| 3 | FinBERT sentiment | – |
| 4 | Company and sector detection | – |
| 5 | Market impact engine | – |
| 6 | Market data | – |
| 7 | Historical validation | – |
| 8 | Watchlists and alerts | – |
| 9 | Frontend integration | – |
| 10 | Testing, Docker, deployment | – |

## Quick start (Windows PowerShell, SQLite, no Redis)

Requires Python 3.12+.

```powershell
cd backend
py -3.12 -m venv .venv          # any 3.12+ works
.\.venv\Scripts\Activate.ps1
pip install -r requirements-dev.txt

# Optional: copy the variables below into a .env file to override defaults
alembic upgrade head              # creates the SQLite schema
python -m scripts.seed_reference_data   # sectors, indices, sources, 10 starter companies
uvicorn app.main:app --reload
```

Open http://127.0.0.1:8000/docs (Swagger) and http://127.0.0.1:8000/api/v1/health.

## Run the tests

```powershell
pytest -q
ruff check app tests scripts
```

Tests use an in-memory SQLite database; no services are needed.

## Docker (PostgreSQL + Redis)

```powershell
docker compose up --build
```

The API container runs migrations and seeding, then serves on http://localhost:8000.
Set `SECRET_KEY` (32+ random characters) and `APP_ENV=production` for real deployments; the app refuses to start in production with the default secret or wildcard CORS.

## Configuration (environment variables or `.env`)

| Variable | Default | Notes |
|---|---|---|
| `APP_ENV` | `development` | `development`, `test`, `production` |
| `DATABASE_URL` | `sqlite+aiosqlite:///./stock_intel.db` | PostgreSQL: `postgresql+asyncpg://user:pass@host:5432/db` (also `pip install -r requirements-postgres.txt`) |
| `REDIS_URL` | *(empty)* | Optional. If empty or unreachable, rate limiting falls back to in-process memory |
| `SECRET_KEY` | insecure placeholder | Generate: `python -c "import secrets; print(secrets.token_urlsafe(48))"` |
| `ACCESS_TOKEN_EXPIRE_MINUTES` | `60` | JWT lifetime |
| `ALLOW_REGISTRATION` | `true` | |
| `CORS_ORIGINS` | `http://localhost:5173` | Comma-separated; Vite dev server |
| `RATE_LIMIT_ENABLED` / `RATE_LIMIT_REQUESTS` / `RATE_LIMIT_WINDOW_SECONDS` | `true` / `120` / `60` | Per client IP; `/health` and docs exempt |
| `TRUST_PROXY_HEADERS` | `false` | Enable only behind a trusted proxy (uses `X-Forwarded-For`) |
| `LOG_LEVEL`, `LOG_JSON` | `INFO`, `true` | JSON logs include `request_id` |
| `SCHEDULER_ENABLED` | `false` | Run background news ingestion inside the API process (one job per source) |
| `NEWSAPI_KEY` | *(empty)* | Optional. Without it the NewsAPI source is reported as `skipped` |
| `NEWS_USER_AGENT` | `StockIntelBot/0.1 (research project)` | Identify yourself to publishers; add a contact URL or email |
| `HTTP_TIMEOUT_SECONDS`, `HTTP_MAX_RETRIES`, `HTTP_BACKOFF_SECONDS` | `20`, `3`, `1.0` | Retries use exponential backoff and honour `Retry-After` |
| `NEWS_CACHE_TTL_SECONDS` | `300` | HTTP response cache (Redis if configured, else in-memory) |
| `RESPECT_ROBOTS_TXT` | `true` | Feed fetches obey robots.txt |
| `NEWS_INITIAL_LOOKBACK_HOURS` | `24` | First-run window for sources that support a time range |
| `DEDUPE_SIMILARITY_THRESHOLD`, `DEDUPE_WINDOW_HOURS` | `0.85`, `72` | Near-duplicate headline matching |
| `DB_POOL_SIZE`, `DB_MAX_OVERFLOW`, `DB_POOL_TIMEOUT`, `DB_POOL_RECYCLE` | `10`, `20`, `30`, `1800` | PostgreSQL pooling |

## API conventions (for the React/TypeScript client)

- Base path `/api/v1`; OpenAPI at `/openapi.json`, so types can be generated (e.g. `openapi-typescript`).
- Timestamps: stored in UTC, returned as ISO-8601 UTC with `Z`; render in IST (`Asia/Kolkata`) on the client.
- Lists return `{ items, total, page, page_size, pages }` (`Page[T]`), query params `page` and `page_size`.
- Errors always return `{ "error": { "code", "message", "details" }, "request_id" }`.
- Auth: `POST /auth/register`, `POST /auth/token` (form: `username`=email, `password`), `GET /auth/me`; send `Authorization: Bearer <token>`.
- Rate-limit headers: `X-RateLimit-Limit`, `X-RateLimit-Remaining`, `Retry-After` (on 429).

## News ingestion (Phase 2)

```powershell
alembic upgrade head                                   # applies migration 0002 (source health columns)
python -m scripts.seed_reference_data                  # sources are created here
python -m scripts.ingest_news --source sample          # offline synthetic fixtures, no network
python -m scripts.ingest_news                          # all active sources (RBI, SEBI, Fed, RSS, GDELT, NewsAPI)
python -m scripts.ingest_news --source gdelt --since 2026-11-01 --until 2026-11-15   # historical backfill
```

Or via the API (superuser only): `POST /api/v1/news/ingest`. To create a superuser, register normally, then set `is_superuser = 1` for that user in the database. Read endpoints are public and rate-limited:

| Endpoint | Purpose |
|---|---|
| `GET /api/v1/news` | Paginated list. Filters: `source`, `q`, `published_from`, `published_to` (timezone-aware), `include_duplicates`, `include_sample`; sort: `sort_by`, `order` |
| `GET /api/v1/news/{id}` | One article, including content when the source provides it |
| `GET /api/v1/news/sources` | Sources with `last_status`, `last_success_at`, `last_error` (fetch health) |
| `POST /api/v1/news/ingest` | Run ingestion now (superuser) |

**Sources** (free first):

| Source | Method | Notes |
|---|---|---|
| RBI (press releases, notifications), SEBI, US Federal Reserve | Official RSS | Verified responding. RBI feeds carry no timezone (treated as IST); some SEBI items give only a date |
| Economic Times Markets, Mint Markets | Public RSS | Only headline and summary are stored, with a link to the original |
| GDELT | DOC 2.0 API | Free, about 3 months of history. Limited to about one request per 5 seconds (throttled and retried); shared IPs may see HTTP 429 |
| NewsAPI | REST, optional | Needs `NEWSAPI_KEY`; the free plan has delay and use limits |
| PIB, Moneycontrol | not fetched | They return HTTP 403 to automated clients; this project does not circumvent that |
| NSE, BSE | not fetched | Automated scraping is restricted; seeded as inactive. A licensed data feed can be added as a new fetcher |
| Sample | Bundled | 14 synthetic `[SAMPLE]` articles (`app/services/news/fetchers/sample.py`), always `is_sample=true` |

**How it works**

1. A *fetcher* per source returns normalised articles. One bad feed or record never aborts the run; problems are reported in the result and stored on the source (`last_status`).
2. `PoliteHttpClient` adds per-host throttling, retries with backoff (429/5xx/timeouts only; a 403 is never retried), `Retry-After` support and response caching. `RobotsChecker` obeys robots.txt for feeds.
3. Each article is validated (title, http(s) URL, not future-dated). We never invent a publication time: unparseable dates are skipped and counted.
4. **Deduplication:** an identical canonical URL (tracking parameters stripped) is skipped. A story already stored from another outlet is *kept but linked* through `duplicate_of_id`, so "duplicate coverage" can feed the scoring engine later. Matching is lexical: identical normalised titles, or ≥ 0.85 word overlap with identical numbers (so "gains 300 points" never matches "gains 500 points"). Official sources (regulators, exchanges) match on identical titles only, because their templated titles differ by one word yet describe different documents.
5. The scheduler (`SCHEDULER_ENABLED=true`) runs one job per source at its `fetch_interval_minutes`. With Redis, a lock prevents several workers from fetching the same source; without it, run a single worker.

**Timestamps and look-ahead bias (important for Phase 7).** `published_at` is the source's publication time in UTC, never the fetch time. Two cases are labelled so backtesting can be careful: `published_at_precision = "date"` (source gave only a day, so treat the time as end of day) and, for GDELT, `raw_metadata.published_at_basis = "gdelt_seendate"` (when GDELT first saw it, never earlier than the true time).

**Beginner notes:** *RSS* is a standard XML format publishers use to list recent articles. *Deduplication* avoids counting one story many times. *Exponential backoff* means waiting 1s, 2s, 4s... between retries so we do not hammer a struggling server. *robots.txt* is a file where a website states which automated access it permits.

## Architecture (Phase 1)

```
app/
  main.py            create_app(): lifespan, middleware, routers
  core/              config, logging, errors, security (scrypt + JWT), rate limit, Redis
  database/          Base, UTC datetime type, engine/session, reference-data seeding
  models/            16 tables (+ index_prices) – see below
  schemas/           Pydantic request/response models, Page[T], error envelope
  repositories/      data access (flush only; the request scope commits)
  services/          auth now; news/sentiment/... are filled in by later phases
  api/               dependencies and /api/v1 routers
migrations/          Alembic (async, SQLite-safe batch mode)
```

Data model: `users`, `news_sources`, `news_articles`, `companies`, `company_aliases`, `sectors`, `stock_prices`, `market_indices` (+ `index_prices`), `sentiment_results`, `event_classifications`, `stock_impact_assessments`, `watchlists`, `watchlist_items`, `alerts`, `backtest_results`, `model_versions`.

Design choices worth knowing:
- **Observed vs estimated:** `sentiment_results` holds model output about text; `stock_impact_assessments` holds *estimates* (`is_estimate`); `stock_prices` holds observed data with `is_delayed`; `backtest_results` carries a no-causation disclaimer. Bundled fixtures must set `news_articles.is_sample = true`.
- **Timestamps** use a `UTCDateTime` type that rejects naive datetimes and always returns UTC-aware values (SQLite would otherwise drop the timezone).
- **Duplicates:** `url_hash` (unique) and `title_hash` (indexed) are in place for Phase 2 deduplication.
- **Enums** are stored as VARCHAR, so PostgreSQL native-enum migrations are never needed.
- **Reference data** (credibility scores, provider symbols) in `app/database/seed_data.py` are editable defaults, not measured facts. Source licensing notes are recorded per source.

## Beginner notes

- **Migration:** a versioned script that changes the database structure. `alembic upgrade head` applies all of them; `alembic downgrade base` reverts.
- **Rate limiting:** caps requests per client per time window to protect the API. With several server workers use Redis so they share counters.
- **JWT:** a signed token proving who you are; the server needs no session storage.
- **Async SQLAlchemy:** relationships are not lazy-loaded automatically; later phases load them explicitly (`selectinload`).
