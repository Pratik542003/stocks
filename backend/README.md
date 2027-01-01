# Indian Stock Market Intelligence – Backend

AI-powered news, sentiment and market-impact analysis for Indian equities.
**Phases 1–8 are implemented, including watchlists, sentiment history and alert delivery.**

> Sentiment and impact figures are model-based estimates for research and education. They are not guaranteed outcomes and not investment advice.

## Roadmap

| Phase | Scope | Status |
|---|---|---|
| 1 | FastAPI setup and database | ✅ |
| 2 | News fetching and deduplication | ✅ |
| 3 | FinBERT sentiment | ✅ |
| 4 | Company and sector detection | ✅ |
| 5 | Market impact engine | ✅ |
| 6 | Market data | ✅ |
| 7 | Historical validation | ✅ |
| 8 | Watchlists and alerts | ✅ |
| 9 | Frontend integration | ✅ (see [../frontend](../frontend/README.md)) |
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
python -m scripts.seed_reference_data   # sectors, indices, sources, the 59-company NIFTY 50 / NIFTY Bank / SENSEX universe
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
| `SENTIMENT_BACKEND` | `auto` | `auto` = FinBERT if torch and transformers are installed, else the word-list baseline; or force `finbert` / `lexicon` |
| `FINBERT_MODEL_NAME`, `FINBERT_REVISION` | `ProsusAI/finbert`, *(empty)* | Any three-class (positive/negative/neutral) Hugging Face model; pin a commit for reproducibility |
| `SENTIMENT_MAX_LENGTH`, `SENTIMENT_BATCH_SIZE`, `TORCH_NUM_THREADS` | `256`, `16`, *(auto)* | CPU inference tuning |
| `SENTIMENT_SUMMARY_CHARS` | `300` | Characters of the summary added to the headline (0 = headline only) |
| `SENTIMENT_AFTER_INGEST`, `SENTIMENT_RUN_LIMIT` | `true`, `200` | Scheduler analyses new articles after each fetch |
| `SCORE_CONFIG` | `{}` | JSON overrides for scoring weights, e.g. `{"recency_half_life_hours": 12, "impact_weights": {"recency": 0.3}}` |
| `ENTITY_NER_BACKEND`, `ENTITY_SEMANTIC_BACKEND` | `auto`, `auto` | `auto` turns each optional model on when installed and falls back to dictionary-only detection if it cannot load; set `none` to disable, or name the backend to make failures errors |
| `ENTITY_NER_MODEL`, `ENTITY_EMBEDDING_MODEL` | `dslim/bert-base-NER`, `sentence-transformers/all-MiniLM-L6-v2` | MIT and Apache-2.0 licensed |
| `ENTITY_SEMANTIC_THRESHOLD` | `0.38` | Cosine similarity needed for the semantic check to vouch for an ambiguous name |
| `ENTITY_AFTER_INGEST`, `ENTITY_RUN_LIMIT` | `true`, `200` | Scheduler runs detection after each fetch (before sentiment) |
| `IMPACT_CONFIG` | `{}` | JSON overrides for impact thresholds and factors, e.g. `{"high": 0.45, "indirect_factor": 0.7}` |
| `IMPACT_AFTER_INGEST`, `IMPACT_RUN_LIMIT` | `true`, `200` | Scheduler classifies events and assesses impact after each fetch (event embeddings follow `ENTITY_SEMANTIC_BACKEND`) |
| `DB_POOL_SIZE`, `DB_MAX_OVERFLOW`, `DB_POOL_TIMEOUT`, `DB_POOL_RECYCLE` | `10`, `20`, `30`, `1800` | PostgreSQL pooling |
| `MARKET_PROVIDER` | `yahoo` | `yahoo` (free, via yfinance) or `sample` (synthetic offline demo data, always flagged `synthetic`) |
| `MARKET_DAILY_LOOKBACK_DAYS` | `730` | First-time daily backfill; later runs fetch only the last few days |
| `MARKET_DELAY_MINUTES` | `15` | A bar stays provisional (`is_final=false`) until its period ended this long ago |
| `MARKET_CONCURRENCY`, `MARKET_REQUEST_DELAY_SECONDS` | `3`, `0.25` | Politeness towards the provider |
| `MARKET_MAX_RETRIES`, `MARKET_RETRY_BACKOFF_SECONDS` | `2`, `1.0` | Exponential backoff on provider errors |
| `MARKET_AFTER_CLOSE_ENABLED`, `MARKET_AFTER_CLOSE_HOUR_IST`, `MARKET_AFTER_CLOSE_MINUTE_IST` | `true`, `16`, `30` | Scheduler refreshes daily prices Mon-Fri after the close (needs `SCHEDULER_ENABLED`) |

## API conventions (for the React/TypeScript client)

- Base path `/api/v1`; OpenAPI at `/openapi.json`, so types can be generated (e.g. `openapi-typescript`).
- Timestamps: stored in UTC, returned as ISO-8601 UTC with `Z`; render in IST (`Asia/Kolkata`) on the client.
- Lists return `{ items, total, page, page_size, pages }` (`Page[T]`), query params `page` and `page_size`.
- Errors always return `{ "error": { "code", "message", "details" }, "request_id" }`.
- Auth: `POST /auth/register`, `POST /auth/token` (form: `username`=email, `password`), `GET /auth/me`; send `Authorization: Bearer <token>`.
- Rate-limit headers: `X-RateLimit-Limit`, `X-RateLimit-Remaining`, `Retry-After` (on 429).
- The React client lives in [`../frontend`](../frontend/README.md). Its API types are generated from this schema: `python -m scripts.export_openapi` writes `../frontend/openapi.json`, then `npm run gen:api` in the frontend regenerates the types, so a breaking API change shows up as a compile error.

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

## Sentiment analysis (Phase 3)

**Install FinBERT (optional, about 1 GB of disk, CPU only, no GPU needed):**

```powershell
pip install torch --index-url https://download.pytorch.org/whl/cpu
pip install -r requirements-ml.txt
```

Without these packages the app still runs, using a small word-list baseline (`lexicon-baseline`) that is **not** FinBERT and is much less accurate; it exists for offline development and tests. The first FinBERT call downloads about 440 MB of weights to the Hugging Face cache (set `HF_HUB_OFFLINE=1` afterwards to forbid network use).

```powershell
python -m scripts.analyze_sentiment --text "TCS reports quarterly profit above estimates" --explain
python -m scripts.analyze_sentiment                 # analyse stored articles that have no sentiment yet
python -m scripts.analyze_sentiment --rescore       # recompute scores later (recency decays); no model needed
```

Analysing about 140 articles took roughly 33 seconds on a laptop CPU.

| Endpoint | Purpose |
|---|---|
| `POST /api/v1/sentiment/analyze` | Classify up to 32 texts (login required). `explain=true` adds the words that most influenced the result (at most 5 texts) |
| `POST /api/v1/sentiment/run` | Analyse stored articles without sentiment (superuser) |
| `GET /api/v1/sentiment/model` | Which backend is active, whether the weights are loaded, licence note |
| `GET /api/v1/news` | Now includes a `sentiment` object; new filter `sentiment=Positive\|Negative\|Neutral` and `sort_by=sentiment_score\|impact_score` |
| `GET /api/v1/news/{id}` | Adds `sentiment.score_breakdown`, showing how each factor contributed |

Each result has the label, `confidence`, the three probabilities, an `explanation`, and the model name and exact version (the Hugging Face commit hash), which are also recorded in `model_versions`. Only one sentiment model version is active at a time; switching models re-analyses articles for the new version and keeps the old results.

**Scores (all weights configurable via `SCORE_CONFIG`, covered by tests):**

- `sentiment_score` (-100..+100) = 100 × (P(positive) − P(negative)) × *reliability*, where reliability blends source credibility and novelty (a repeat of an already-reported story counts for less).
- `impact_score` (0..100) = weighted mean of sentiment strength, credibility, recency (half-life 24 h), and how many outlets repeated the story.
- `confidence_score` (0..1) = model confidence, scaled down when factors are still missing.
- Factors that do not exist yet (company relevance, event importance, historical reaction; Phases 4, 5, 7) are listed under `unavailable_factors` and left out, with the remaining weights renormalised. They are never guessed.

**Read this before trusting the numbers**

- **Sentiment is not price impact.** FinBERT judges the *tone of the wording*, not the economics. In our own check it labelled "RBI announces repo rate reduction" **Negative** (the word "reduction"), although rate cuts are generally seen as good for banks, real estate and autos; it also read "Fed holds rates steady, signals cautious outlook" as Negative. Turning news into expected market effect is the job of the Phase 5 impact engine. Until then `impact_score` is a news-prominence proxy, not a market-impact estimate.
- `confidence` is the model's softmax probability, not a measured accuracy. Confident predictions can be wrong.
- FinBERT was trained on full sentences, and an unpunctuated headline can flip its answer, so the wrapper adds a full stop when missing (regression-tested against the real model).
- English only: non-English articles are skipped. Long summaries dilute the headline, so only the first 300 characters are used.
- **Licence:** `ProsusAI/finbert` is CC BY-NC-SA 4.0, **non-commercial use only**. That is fine for a free personal or educational project; for anything commercial, set `FINBERT_MODEL_NAME` to a model whose licence permits it (check the licence and its training data).
- Explanations come from *occlusion*: each word is removed in turn and the drop in the predicted class's probability is measured. It reflects model behaviour but is slow, so it is on-demand only.

Run the real-model tests with `$env:RUN_ML_TESTS="1"; pytest tests/test_finbert_real.py` (they are skipped by default).

**Beginner notes:** *FinBERT* is a language model (BERT) further trained on financial text. *Softmax* turns the model's raw outputs into three probabilities that add up to 1. *Batching* classifies many texts in one pass, which is faster on a CPU. *Half-life* means the recency weight halves every 24 hours.

## Company and sector detection (Phase 4)

**Scope: only the NIFTY 50, NIFTY Bank and SENSEX companies.** A company in more than one index is stored and counted **once** (5 NIFTY Bank members are also in NIFTY 50, and all 30 SENSEX members are in NIFTY 50 as of the snapshot), so the universe is **59 unique companies**. Each row carries `in_nifty50`, `in_niftybank` and `in_sensex` flags. Companies outside the universe (e.g. Wipro) are deliberately ignored. A company that leaves the universe is deactivated by the seed, never deleted.

| Index | Source | Notes |
|---|---|---|
| NIFTY 50, NIFTY Bank | NSE Indices constituent files | Official; include ISIN and industry |
| SENSEX | Wikipedia "List of BSE SENSEX companies" via the MediaWiki API | BSE blocks automated access (HTTP 403), so this is a **secondary source; verify it against BSE**. You can supply your own list with `--sensex-csv` (columns `Symbol`, `BSE Code`) |

The bundled snapshot (`app/services/entity_detection/universe_snapshot.py`, as of 2026-12-30) works offline. Index membership changes, so refresh it from time to time: `python -m scripts.refresh_universe`, review the diff, then `python -m scripts.seed_reference_data`. Note that Tata Motors is now `TMPV` (Tata Motors Passenger Vehicles) in the index; "Tata Motors" is kept as a lower-confidence former name that maps to it.

```powershell
python -m scripts.seed_reference_data                       # 19 sectors, 59 companies, ~220 aliases
python -m scripts.detect_entities --title "Larsen & Toubro secures new orders"
python -m scripts.detect_entities --title "Lt Governor inaugurates metro line"   # shows why it is rejected
python -m scripts.detect_entities                           # stored articles not yet analysed
```

**How a company is detected** (every layer is explained in the `evidence` and `rejected` lists):

1. *Dictionary matching* of full names, tickers, abbreviations, brands, subsidiaries ("Jio Platforms" → Reliance), former names and group names ("Tata Group" → four companies, weakly), longest match first, with no overlaps.
2. *Casing rules.* Tickers and abbreviations must be upper-case: "Lt Governor" is not `LT`. Upper-case headlines cannot use casing, so ambiguous names then need context.
3. *Context rules for ambiguous names* (Titan, Trent, Eternal, IndiGo, Reliance, ITC, LT, BSE ...): accepted only with strong evidence (the full company name elsewhere in the text, or an exchange prefix such as "NSE: ITC") or a company-flavoured word nearby (shares, results, Q3 ...) or high semantic similarity. Blocker words stop "BSE Sensex", "SBI Cards", "ITC Hotels" and "at BSE" (venue). Exchange names are stricter: market-wide words such as "Nifty" do not count.
4. *NER* (`dslim/bert-base-NER`) is **evidence, never a decision**: a person/place tag vetoes an ambiguous match ("Trent Alexander-Arnold"); an organisation tag only adds support (NER calls "Titan submarine" an organisation). It also resolves misspelled names by near-match, but only on the distinctive words, so "Small Finance Banks" never becomes AU Small Finance Bank.
5. *Semantic similarity* (`all-MiniLM-L6-v2` embeddings of the article vs a short company profile) can vouch for an ambiguous name that has no cue word. Threshold 0.38, calibrated on about 20 real sentences (genuine uses scored 0.40–0.65, everyday uses 0.04–0.35); a small sample, so tune `ENTITY_SEMANTIC_THRESHOLD`.

**Scores per mention:** `confidence` is our belief that the text refers to the company (name 0.90, ticker 0.85, former name or subsidiary 0.70, group 0.50, near-match 0.65). `relevance` is how central it is: confidence × position (title 1.0, summary only 0.65) × frequency, diluted for list-style stories ("top gainers: ..."). Neither is a probability.

**Sectors.** The 16 sectors from the brief plus 3 that index members need (Consumer Durables, Consumer Services & Retail, Cement & Construction Materials; e.g. Asian Paints, Titan, Eternal, UltraTech). Company → sector comes from NSE's industry with documented overrides (banks = NIFTY Bank members, BEL → Defence, IndiGo → Aviation, Coal India → Energy, hospitals → Pharma). An article's sectors come from its companies, from keyword rules and from semantic similarity, each with evidence. Keyword rules prefer precision (bare "bank" is not a signal because of "Bank of England"). Sector tags say what an article is *about*, not how it will affect the sector; that is Phase 5.

**Scoring link.** Relevance now feeds the `company_relevance` factor of the Phase 3 scores. An article where nothing was detected stays "unknown" rather than 0, because macro news names no company yet may matter to many. Run `python -m scripts.analyze_sentiment --rescore` after detection to refresh stored scores.

| Endpoint | Purpose |
|---|---|
| `GET /api/v1/stocks` | The 59 stocks. Filters: `q`, `sector`, `index` (NIFTY50, NIFTYBANK, SENSEX) |
| `GET /api/v1/stocks/{ticker}` | One stock with all aliases |
| `GET /api/v1/stocks/{ticker}/news` | News mentioning it, with `relevance` and `match_type` |
| `GET /api/v1/stocks/{ticker}/sentiment` | Relevance-weighted sentiment of the news over `days`, by IST day |
| `GET /api/v1/sectors`, `GET /api/v1/sectors/{sector}/sentiment` | Sectors with counts; sector news-sentiment timeline |
| `GET /api/v1/news` | Now includes `companies` and `sectors` per article; filters `ticker`, `sector`, `min_relevance` |
| `POST /api/v1/entities/analyze` | Ad-hoc text → companies, sectors, evidence and **rejected candidates with reasons** (login required) |
| `POST /api/v1/entities/run` | Detect in stored articles (superuser) |

The sentiment timelines summarise what the *news said* (model-estimated tone); they say nothing about price movement. The scheduler now runs ingest → entities → sentiment.

**Limits to know**

- Precision is favoured over recall: an ambiguous mention without context is skipped, and only the 59 companies are known. Misspellings are caught only when NER is on.
- Detection runs on the title plus the summary (up to 1,200 characters), not full article text.
- "HDFC" on its own is not matched (it could mean the bank, HDFC Life or HDFC AMC). Group mentions ("Tata Group") are weak signals.
- `ProsusAI/finbert` is non-commercial (see Phase 3). The NER (MIT) and embedding (Apache-2.0) models are permissively licensed; they add about 520 MB of downloads. With both set to `none`, detection is dictionary-only and fast.
- On live news (269 articles, real models), reviewing every detection found two false-positive patterns (BSE as a trading venue, a generic bank category near-matching AU Small Finance Bank); both are fixed and have regression tests. This was a manual review, not a measured accuracy.

Run the real-model tests with `$env:RUN_ML_TESTS="1"; pytest tests/test_entity_real.py`.

**Beginner notes:** *NER* (named-entity recognition) labels words as organisations, people or places. *Embeddings* turn text into numbers so that similar meanings are close together; *cosine similarity* measures how close (1 = same direction). An *alias* is any other way a company is written. *Precision* is the share of detections that are right; *recall* is the share of real mentions found.

## Event classification and market impact (Phase 5)

This is where the Phase 3 caveat is resolved: **news tone is not market effect**. FinBERT reads "repo rate *reduction*" as negative wording, but a rate cut is generally good for housing and autos. The impact engine therefore works from *what happened* (the event and its variant), not from the tone.

```powershell
python -m scripts.assess_impact --title "RBI announces repo rate reduction of 25 bps" --source rbi --credibility 0.95
python -m scripts.assess_impact --title "Brent crude surges 4%" --source rss-markets
python -m scripts.assess_impact                 # stored articles: classify events, then assess impact
python -m scripts.assess_impact --redo          # re-assess recent articles (e.g. after sentiment arrived)
```

**1. Event classification** (21 types plus none; hybrid):
- *Rules:* word-bounded regex patterns per type, combined as a noisy-OR (title matches count fully, summary half). Source slugs give small priors (e.g. SEBI items lean regulatory) but a prior alone never creates an event.
- *Embeddings:* the article is compared with each event's description and example headlines (`all-MiniLM-L6-v2`, the same model as Phase 4; money amounts are scrubbed first, because "Rs 500 crore" otherwise makes a film's box office look like an order win). An embedding-only event needs a high score *and* a clear margin over the next event.
- *Suppressors:* routine items are not decisions (an RBI liquidity *auction* is not a policy decision).
- Each classification stores the **variant** (what it did: easing / tightening / hold, rising / falling, beat / miss, upgrade / downgrade, escalation, outflow ...), whether the evidence for it was strong, the **magnitude** when the text states it (25 bps, 4%; otherwise never guessed), and whether the news is an **expectation** ("RBI *may* cut"), which lowers confidence. Negations ("does *not* cut") are respected.

**2. Impact estimates** (`stock_impact_assessments`), per article, for sectors and for stocks in the tracked universe:

| Field | Meaning |
|---|---|
| `direction` | Bullish, Bearish, Neutral or Mixed: the *expected* effect, from event variant x editable rules |
| `impact` | Very High, High, Moderate, Low, Negligible, from a numeric `severity_score` = event importance x magnitude x source credibility x how strongly the sector reacts (x relevance for company events). Negligible estimates are not stored |
| `confidence` | Rule-engine certainty (event confidence x variant certainty x rule trust x credibility, halved-ish when hedged, capped at 0.9). Not a calibrated probability |
| `time_horizon` | Intraday, 1-3 days, 1 week, 1 month, Long term: an editorial prior per event type |
| `relation` | `direct` (the stock is named) or `sector` (reached through its sector, with a 0.85 factor) |
| `evidence` | The steps that produced it (event, variant, magnitude, rule, source credibility) |

Macro events (RBI/Fed policy, rates, inflation, GDP, crude, rupee, FII flows, geopolitics) map to sectors through `app/services/impact/rules.py`: for example crude rising → Aviation Bearish, paints (Asian Paints) Bearish, producers Bullish, oil marketing *Mixed* ("context dependent"), with company overrides (ONGC Bullish, Reliance Mixed). A rate cut → Real Estate Bullish, Autos Bullish, **Banking Mixed** (cheaper funding and loan demand vs margin pressure); NBFC lenders Bullish. Policy events (Budget, government) take their sectors from the article and need a supportive/burdensome stance. Company events (results, orders, ratings, M&A, dividends, leadership) apply to the named companies only: M&A targets Bullish, acquirers Mixed (from word order); results beat/miss; when the variant is unclear the direction falls back to the news tone with lower certainty and says so. Targeted rules (for example "Pharma exporters only") make no sector-wide claim. Edit the rules file and the engine version changes (a hash of the rules), so affected articles are re-assessed automatically.

The `GET /api/v1/impact/rules` endpoint lists every rule with its rationale. Thresholds and factors are configurable (`IMPACT_CONFIG`) and tested.

**API**

| Endpoint | Purpose |
|---|---|
| `POST /api/v1/impact/analyze` | Headline (+ optional summary, source) → event, tone, impact in the shape of the brief's example (`impact_level`, `affected_sectors`, `affected_stocks`, `time_horizon`, `is_illustrative`), plus a `tone_note` when wording and effect disagree. Login required; nothing stored |
| `POST /api/v1/impact/run` | Classify events and assess impact for stored articles (superuser; `redo` to refresh) |
| `GET /api/v1/impact/rules` | The editable rules and rationales |
| `GET /api/v1/events`, `GET /api/v1/events/types` | Classified events (filter by type); the catalogue with variants, importance and horizon |
| `GET /api/v1/stocks/{ticker}/impact`, `GET /api/v1/sectors/{sector}/impact` | Recent estimates with the article's headline and tone alongside |
| `GET /api/v1/news`, `/news/{id}` | Now include `event_type`, `event_variant`, `impact_level`, `affected_sectors`; the detail adds the full `impact` analysis |

`event_importance` is now a real factor in the Phase 3 scores (an RBI decision outweighs an IPO headline). Run the scheduler or `scripts.assess_impact` after sentiment; pipeline order is entities → events → sentiment → impact.

**Limits to know (read before trusting any number)**

- **These are rule-based expectations, not forecasts.** The rules are textbook relationships written by hand; they are not learned from price data and are not yet validated. Phase 7 backtests how often they held. "Historical reaction" remains an unavailable scoring factor until then.
- **Evidence of quality is thin.** Rules were tuned while looking at a 14-article fixture set and a 26-headline hand-written dev set (the hybrid found 19 of 20 events, ignored all 6 non-market headlines, but several of its rules were improved after seeing those probes). On 169 live articles I reviewed the labels by eye and fixed what I found (liquidity auctions, "Investors" read as buying, spurious estimates for regulator notices); that is a manual review, not a measured accuracy.
- Direction needs a recognised variant. Headlines without cue words ("Fed minutes released") yield an event but no direction, and the response says so in `notes`.
- Estimates for the tracked companies reach them through sector rules, so one macro article creates many rows (capped at 40). Sector-level rows are usually more meaningful than any single stock row.
- `severity` blends editorial priors (importance, strength); `Low` and `Negligible` mean "rules say small", not "measured small". Dividend and leadership news usually falls below the floor.
- English only; titles plus the first 400 characters of the summary.

**Beginner notes:** *Variant* is what the event actually did (a cut vs a hike changes everything). *Noisy-OR* combines independent hints so that more agreeing evidence raises confidence without exceeding 1. *Severity* here is a rule-based size of the expected reaction. *Hedged* news ("may", "likely", "ahead of") is an expectation rather than a fact. A *prior* is a starting belief you set by hand, which data should later confirm or correct.

## Market data (Phase 6)

Prices are **observed data** (what the market did), kept strictly apart from the news-based **estimates** of Phases 3-5. This phase only collects and serves prices; Phase 7 uses them to test whether the estimates held up.

```powershell
pip install -r requirements.txt                  # now includes pandas, yfinance, exchange_calendars
alembic upgrade head                             # migration 0005 adds is_final to the price tables
python -m scripts.seed_reference_data            # also seeds the sector indices
python -m scripts.fetch_prices                   # 59 stocks + 11 indices, 2 years of daily bars (~2 min first time)
python -m scripts.fetch_prices --tickers TCS NIFTY50 --interval 15m --days 5   # intraday (Yahoo keeps ~60 days)
python -m scripts.fetch_prices --status          # what is stored, per stock, no network
```

Offline demo without internet: `MARKET_PROVIDER=sample` generates a deterministic random walk on the real trading calendar. It is **not real data**: it is stored as provider `sample`, never mixed with real rows, and the API reports `status: "synthetic"`.

**Provider abstraction** (`app/services/market_data/providers.py`): anything implementing `MarketDataProvider.fetch(symbol, interval, start, end)` can be plugged in (a paid vendor would sit next to `YahooProvider`). A provider returns no bars for an unknown symbol and raises `ProviderError` on failure; the service retries with backoff and reports each symbol as `ok`, `up_to_date`, `no_data` or `failed`, so one bad symbol never aborts a refresh and nothing is ever filled in.

**What is stored** (`stock_prices`, `index_prices`): open, high, low, close, adjusted close, volume, `pct_change` (close-to-close vs the previous bar in the stored series), provider, `is_delayed`, `is_final`. Daily bars use the 09:15 IST session open as their timestamp (UTC in the database); intraday bars (15m, 1h) use the bar start. Indices: NIFTY 50, SENSEX, NIFTY Bank and eight NIFTY sector indices (IT, Pharma, Auto, FMCG, Energy, Metal, Infrastructure, Realty). Oil & Gas, Defence, Telecom, Chemicals, Aviation, Renewable Energy, Financial Services and the three extra sectors have no free index on Yahoo and are not listed rather than approximated.

**Partial bars and look-ahead.** A bar is `is_final` only once its period has ended plus `MARKET_DELAY_MINUTES`. Still-forming bars are stored (so the dashboard can show today's move) but flagged, hidden from `/stocks/{t}/prices` unless `include_partial=true`, overwritten by the next refresh, and **must never feed a backtest**.

**Trading calendar** (`calendar.py`): holidays come from `exchange_calendars` (BSE/XBOM; NSE shares its holidays). The library records holidays only up to the end of 2026; beyond that, weekdays are assumed open and `calendar_verified` is `false` in `/market/status` so clients can say so.

**API**

| Endpoint | Purpose |
|---|---|
| `GET /api/v1/stocks/{ticker}/prices` | OHLCV bars (oldest first; `interval` 1d/1h/15m, `days`, `limit`, `include_partial`) with a `data` quality block and, for daily bars, a `performance` block: returns over 1d, 5d, 1m, 3m, 6m, 1y and year-to-date (adjusted close), 52-week closing high/low, 30-session volatility |
| `GET /api/v1/market/overview` | Benchmarks, sector indices, breadth (advancers/decliners among the 59 tracked stocks), top gainers/losers, market status |
| `GET /api/v1/market/status` | Open / pre-open / closed, reason, next open, last completed session |
| `GET /api/v1/market/sentiment` | Aggregate *news* tone over `days` (scored, non-duplicate articles touching the tracked universe or with a classified event; samples excluded unless `include_sample=true`) |
| `POST /api/v1/market/refresh` | Superuser: fetch and store prices now (`scopes`, `tickers`, `interval`, `days`, `force`) |

`data.status` says how far to trust the numbers: `delayed` (current as of the last session, but never real-time), `stale` (behind the market), `unavailable` (nothing stored; the response says so instead of inventing values) or `synthetic`. `data.warnings` lists problems found in the returned bars.

**Limits found while checking real data (59 stocks, 2 years)**

- **Yahoo is unofficial, delayed, and for personal/non-commercial use.** Respect its terms; for anything commercial use a licensed provider through the abstraction. It can rate-limit or change without notice.
- **The provider has gaps.** On the day I checked, 10 of 59 stocks had no bar for the previous session. Gaps are reported in `data.warnings` ("N trading sessions have no bar"); they are not interpolated, and changes across a gap span more than one session.
- **Filler bars on holidays.** Yahoo pads some holidays with a zero-volume copy of the previous close (seen on 15 Jan 2026). Zero-volume stock bars are discarded. Genuine special sessions (Muhurat trading on Diwali) are kept and flagged as bars on a closed day.
- **Corporate actions are not always adjusted.** Tata Motors' demerger (-40% on 14 Oct 2025, ticker now `TMPV`) and a -33% day for Trent appear as raw moves even in adjusted close. Daily moves beyond 20% raise a warning; verify before relying on returns across them.
- Index volume is reported as zero by Yahoo and stored as `null`. Tickers can change (`TATAMOTORS.NS` no longer exists on Yahoo; the universe uses `TMPV.NS`).
- Breadth and movers use the tracked 59 stocks, not the whole exchange. `/market/overview` loads one query per index, which is fine at this size.

**Beginner notes:** *OHLCV* = open, high, low, close, volume for a period. *Adjusted close* corrects past prices for dividends and splits so returns are comparable. *Delayed* means the quote is minutes old, not live. *Trading session* is one day the exchange was open; "21 sessions" is roughly a month. *Breadth* counts how many stocks rose versus fell: a rally in few stocks looks different from a broad one. *Look-ahead bias* is using information that was not yet available at the time (for example a bar still forming); it makes backtests look better than reality, which is why partial bars are flagged.

## Historical impact validation (Phase 7)

Phases 3-5 produce *estimates*; Phase 6 stores *observed* prices. Phase 7 lines them up: after each article was published, how did the stock actually move, and did the estimated direction match? It is a measurement of association, **not** proof that the news caused the move.

```powershell
alembic upgrade head                        # migration 0006: backtest_runs + result grouping columns
python -m scripts.run_backtest              # needs stored estimates (assess_impact) and prices (fetch_prices)
python -m scripts.run_backtest --horizons 1d 5d --since 2026-10-01 --groups overall event_type sentiment
python -m scripts.run_backtest --target sector                # validate sector estimates against sector indices
python -m scripts.run_backtest --reaction-base previous_close # include the overnight gap
python -m scripts.fetch_prices --interval 15m --days 30       # optional: enables the 15m / 1h horizons
```

**What is measured.** For every stored estimate (excluding duplicate coverage and, by default, `[SAMPLE]` fixtures): stock return, benchmark return (NIFTY 50 by default) over the *identical* window, and **abnormal return = stock return - benchmark return**. Horizons: 15 minutes, 1 hour (need intraday bars), and 1, 3, 5, 20 trading days. Windows whose prices are not yet available are skipped and counted (`horizon_not_elapsed`, `missing_bar`, `intraday_unavailable`), never estimated.

**How look-ahead bias is prevented** (`app/services/backtesting/windows.py`, covered by tests):

| News arrived... | Entry price | Why |
|---|---|---|
| before the open, after the close, on a weekend or holiday (`next_open`) | the next session's **opening** price | the first price anyone could trade; "1 day" = that whole session |
| during a session, intraday bars stored (`intraday`) | **open of the first 15-minute bar** starting at or after publication | nothing before the news is used |
| during a session, daily bars only (`session_close`) | that session's **close**; "1 day" = the next session | the move earlier that day may already include the reaction, so the news-day move is deliberately not measured |

- "k trading days" = through the close of the k-th session that opens at or after the entry time, using the exchange calendar (holidays, weekends).
- Date-only items (e.g. SEBI circulars have no time of day) count as published at 23:59 IST.
- Only **final** bars are used, so a still-forming bar can never leak into a result; future price changes provably do not alter earlier horizons (tested).
- "Meaningful move" thresholds use the volatility of the stock's *daily abnormal returns over the 60 sessions before entry*.
- `reaction_base=previous_close` is the standard event-study alternative for after-hours news: it measures from the last price *before* the news, so it includes the overnight gap (not tradeable, but shows the total reaction). The default `open` is the conservative, tradeable choice.
- `latency_minutes` delays the earliest action after publication.

**Metrics** (every row: a horizon x a group; groups are `overall`, `event_type`, `sentiment`, `direction`, `impact_level`, `relation`, `entry_basis`):

| Metric | Meaning |
|---|---|
| average return / benchmark / abnormal return (and medians) | in percent |
| `directional_accuracy` | share of news days on which the Bullish/Bearish estimate matched the sign of the abnormal return. Neutral/Mixed estimates and exact-zero moves are not scored. For `sentiment` groups it scores the news *tone* (Positive = up), which tests the Phase 3 caveat that tone is not impact |
| 95% interval and p-value | Wilson interval and exact binomial test against a coin flip |
| `false_positive_rate` | of the *flagged* calls (Bullish/Bearish at Moderate impact or above), the share with **no meaningful move in the predicted direction** (move smaller than 1 sigma, or the opposite way). Reported with `chance_false_positive_rate`, what a coin-flip direction would give (about 0.88 on real data): only a rate clearly below that means the calls carry information. (Strictly this is a false discovery rate; there are no non-flagged "negatives" to compute a classical FPR from.) |
| `reliability` | `sufficient` only with at least `min_sample` (30) **news days** |

Accuracy counts each *news day* once, not each stock or article: ten stocks reacting to one RBI announcement, or three headlines about the same day, are one piece of evidence. Early on I counted per article and the sector check looked "significant" (p = 0.00); counting per news day made it p = 0.15, which is why the day is the unit.

**API**: `POST /api/v1/backtest/run` (superuser; background by default, `wait=true` inline; refuses synthetic prices unless `allow_synthetic`), `GET /api/v1/backtest/results?run_id=&horizon=&group_type=` (latest completed run by default), `GET /api/v1/backtest/runs`. Each run stores its exact parameters, price provider, skip counts per horizon and a few worked examples (best hits and misses at 1 day) so a human can sanity-check the arithmetic. Interrupted runs are marked failed at startup.

**What the first real run showed (67 articles, ~1,100 stock estimates, Oct-Dec 2026, free Yahoo prices).** Everything is `insufficient`: the stored news falls on only 12-13 distinct news days. Directional accuracy was 0.55-0.66 with 95% intervals spanning 0.3-0.9, and p-values 0.4-1.0, so these data neither support nor contradict the rules. Flagged-call false-positive rates (0.95-1.0) sit slightly above the coin-flip baseline (0.87-0.88). To get a meaningful answer you need months of news ingested continuously (or a longer GDELT backfill) so that each group has dozens of news days. I did not tune any rule against these numbers.

**Limits to know**

- **Not causal.** Other news, market-wide moves and noise all move prices. Abnormal return only removes the benchmark's move (a simple market adjustment, not a full factor model).
- **Small samples dominate.** Read `reliability`, the interval and the news-day count before the percentages. Many groups (single event types) have a handful of days.
- **Overlapping windows.** A stock with several articles in a week gives overlapping, dependent observations; the day-level unit softens but does not remove this.
- **Provider data issues carry through** (gaps, unadjusted corporate actions; see Phase 6). Extreme moves are not excluded, so means can be dragged by a single event; medians are stored too.
- **In-sample caution.** The impact rules were hand-written and tuned on small sets, not on these prices. If you tune rules on a backtest, validate on news published *after* the tuning.
- Free intraday history is about 60 days, so 15m / 1h results only cover recent news.
- Sector validation covers the 8 sectors that have a free index; estimates for other sectors are counted as `no_target_prices`.

**Beginner notes:** *Abnormal return* is what the stock did beyond what the whole market did. *Look-ahead bias* is peeking at information that did not exist yet; it makes any system look smarter than it was. *Confidence interval*: the range the true hit rate plausibly lies in; if it includes 50% the result is indistinguishable from guessing. *p-value*: how surprising the result would be if the system were a coin flip (small = surprising). *Clustering*: observations that share a cause (the same day or story) count as one, otherwise the sample looks larger than it is.

## Watchlists and alerts (Phase 8)

The scheduler runs ingestion → entity detection → event classification → sentiment → impact → alert evaluation. Each stage has its own database transaction. `WatchlistRepository` reads the user's stocks and sectors. `AlertService` applies the rules in `app/services/notifications/matching.py` and writes the inbox event and its channel jobs together. The WebSocket hub handles live delivery. Email and Telegram are optional.

### Install, upgrade and test on Windows

From the project root in PowerShell, use the existing environment or create one with Python 3.12 or newer.

```powershell
Set-Location backend
if (-not (Test-Path .venv)) { py -3.12 -m venv .venv }
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements-dev.txt
if (-not (Test-Path .env)) { Copy-Item .env.example .env }
python -m alembic upgrade head
python -m scripts.seed_reference_data
python -m pytest -q tests/test_alerts_service.py tests/test_notifications.py tests/test_websocket.py tests/test_alert_migrations.py
python -m uvicorn app.main:app --host 127.0.0.1 --port 8000 --ws-max-size 65536
```

Revision `0007` adds `alerts.cooldown_minutes`, `alert_events` and `alert_deliveries`. Revision `0008` fixes the duplicate constraint names in older SQLite watchlists. Back up an existing database before upgrading. The local defaults use SQLite, leave background fetching off and require no paid service. Tests use isolated databases, mock provider responses and real local WebSocket connections.

### Try it locally

Open [Swagger](http://127.0.0.1:8000/docs) or run this in another PowerShell terminal. This creates a local account with a randomly generated password for this session. Keep the password if you want to sign back in.

```powershell
$api = "http://127.0.0.1:8000/api/v1"
$login = @{username="watch-$([guid]::NewGuid().ToString('N'))@example.com"; password=[guid]::NewGuid().ToString('N')}
$account = @{email=$login.username; password=$login.password} | ConvertTo-Json
Invoke-RestMethod "$api/auth/register" -Method Post -ContentType application/json -Body $account
$token = Invoke-RestMethod "$api/auth/token" -Method Post -Body $login
$headers = @{Authorization="Bearer $($token.access_token)"}
$list = Invoke-RestMethod "$api/watchlists" -Headers $headers -Method Post -ContentType application/json -Body '{"name":"Core","tickers":["TCS","INFY"],"sectors":["banking"]}'
$rule = @{name="Core impact"; trigger_type="high_impact_news"; watchlist_id=$list.id; min_impact_level="High"; channels=@("websocket"); cooldown_minutes=30} | ConvertTo-Json
Invoke-RestMethod "$api/alerts" -Headers $headers -Method Post -ContentType application/json -Body $rule
Invoke-RestMethod "$api/watchlists/$($list.id)/news?page=1&page_size=10" -Headers $headers
Invoke-RestMethod "$api/watchlists/$($list.id)/sentiment?days=30" -Headers $headers
Invoke-RestMethod "$api/alerts/test" -Headers $headers -Method Post -ContentType application/json -Body '{"channels":["websocket"]}'
Invoke-RestMethod "$api/alerts/events?unread_only=true" -Headers $headers
```

An empty inbox is expected until eligible news arrives. The test endpoint sends a diagnostic without creating an event. It allows five test requests per account per minute when rate limiting is enabled. A disconnected WebSocket reports `skipped`. The automated scheduler test exercises a complete offline example with a mock RSS feed, including duplicate ingestion and history.

### Private API

All paths below use `/api/v1` and bearer authentication. Another user's IDs return 404. Lists of rules and watchlists are bounded by the account limits in `.env.example`.

| Method and path | Purpose |
|---|---|
| `POST /watchlists`, `GET /watchlists` | Create a named list, optionally with tickers and sector slugs, or list your watchlists |
| `GET`, `PATCH`, `DELETE /watchlists/{id}` | Read, rename, edit description or delete. Deletion also removes linked rules and their history |
| `POST /watchlists/{id}/items`, `DELETE /watchlists/{id}/items/{item_id}` | Add either `{"ticker":"TCS"}` or `{"sector":"banking"}`. Repeated additions are harmless. Remove by item ID |
| `GET /watchlists/{id}/news` | Newest first, with `page`, `page_size`, `min_relevance` and `include_sample` |
| `GET /watchlists/{id}/sentiment` | Daily IST history per item with `days`, `threshold`, `include_sample` and a comparison with the baseline |
| `POST /alerts`, `GET /alerts` | Create or list rules |
| `PATCH`, `DELETE /alerts/{id}` | Pause with `{"is_active":false}`, change thresholds or channels, or delete the rule and its history |
| `GET /alerts/events` | Inbox with delivery details, `unread_only`, `trigger_type`, `page`, `page_size` |
| `POST /alerts/events/{event_id}/read`, `POST /alerts/events/read-all` | Mark one or all events as read |
| `PATCH /auth/me`, `POST /alerts/test` | Save or clear a Telegram destination and test selected channels |
| `POST /alerts/evaluate` | Superuser only. Evaluate all active accounts and dispatch queued jobs |

### What causes an alert

| `trigger_type` | Condition |
|---|---|
| `high_impact_news` | An estimated impact reaches High by default |
| `watchlist_news` | A watched ticker or sector meets the relevance threshold. Requires a watchlist |
| `sentiment_change` | A watched item's recent score moves by at least the selected number of points. Requires a watchlist |
| `regulatory_announcement` | RBI or SEBI source, or a regulatory action classification |
| `earnings_announcement` | Earnings or quarterly results naming a tracked company |
| `global_event` | Fed policy, global economy, geopolitics or crude oil with at least Moderate estimated impact by default |

Attach a `watchlist_id` to restrict any rule. Article rules use non-duplicate, impact-analysed news published since rule creation and within `ALERT_MAX_ARTICLE_AGE_HOURS` (24 by default). Future publications wait. Samples are excluded unless `ALERT_INCLUDE_SAMPLE=true`. The feed and sentiment views have their own `include_sample` switch. `ALERT_MIN_COMPANY_RELEVANCE` and `ALERT_MIN_SECTOR_SCORE` default to 0.5.

**Sentiment** measures the tone of coverage on a −100 to +100 scale. More relevant articles have greater weight. By default, the most recent 24 hours need two scored articles and the preceding seven days need three. A move from +20 to −10 is a drop of 30 points and crosses the default 25-point threshold. Missing evidence gives a null change. A shift can trigger once per item per IST day and needs a recent scored article published since the rule was created. The `ALERT_SENTIMENT_*` settings control these windows and counts.

**Impact** estimates how much the news could matter. High impact alone gives no direction or guaranteed price move. Article triggers accept `min_impact_level` from Negligible through Very High. Use `sentiment_change_threshold` for changes, or set `ALERT_DEFAULT_SENTIMENT_CHANGE`. The optional `min_abs_sentiment_score` floor applies to the article score or the recent weighted mean for a change rule.

### Background operation and delivery

- Set `SCHEDULER_ENABLED=true` in `.env` and restart to fetch enabled sources automatically. Keep `ALERT_AFTER_INGEST=true` and the analysis stages enabled. With the scheduler off, `python -m scripts.run_alerts` evaluates stored analyses once. Both manual evaluation paths can send real messages when configured.
- Each rule records an article only once. At most `ALERT_MAX_EVENTS_PER_RUN` matches per rule send in one pass (default 10). A nonzero `cooldown_minutes` permits one match per interval. Additional matches remain in the inbox with `suppressed=true` and a reason. They do not send later.
- Channel jobs move from `pending` to `sending` to `sent`, `skipped` or `failed`. A later evaluation resumes unclaimed jobs. A stale in-flight job is marked failed with unknown outcome to avoid blindly resending a message that may have arrived. Provider acceptance and Redis relay do not prove the recipient saw the message.
- **WebSocket** connects at `ws://127.0.0.1:8000/ws/market-updates`. Public `news` starts at `WS_BROADCAST_MIN_LEVEL` (High). Send `{"action":"subscribe","tickers":["TCS"],"sectors":["banking"]}` to filter public updates by either field. `{"action":"unsubscribe"}` restores all public news. `{"action":"ping"}` receives a pong.
- For private `alert` messages, send `{"action":"auth","token":"<access_token>"}` after the hello message. Use the bare token inside the frame. The authenticated response includes the unread count and five recent unread events. Reauthenticate after expiry. Public subscriptions never grant private access. Use HTTPS and WSS outside localhost and set explicit `CORS_ORIGINS`.
- Run one API worker without Redis. Set the same private `REDIS_URL` in cooperating processes for cross-worker WebSocket delivery, including CLI evaluation. Keep separate deployments on isolated Redis services. Without Redis, the CLI can persist events but cannot reach sockets in the API process.
- **Telegram** requires `TELEGRAM_BOT_TOKEN` and a chat where the bot can send messages. Save your own destination with `PATCH /auth/me` and `{"telegram_chat_id":"123456789"}`. Send null to unlink. **Email** uses the account email and `SMTP_HOST`, `SMTP_PORT`, `SMTP_FROM`, optionally `SMTP_USERNAME` and `SMTP_PASSWORD`. STARTTLS defaults to true on port 587. Test only destinations you control. Destination ownership is not verified by the test endpoint. Restrict registration to trusted users when enabling outbound delivery.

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
