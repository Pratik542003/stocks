# Market Intelligence: frontend

A React + TypeScript client for the [backend](../backend/README.md) (Indian stock market news, sentiment and
impact analysis).

**Stack:** React 19, TypeScript, Vite, Tailwind CSS v4, Recharts, TanStack Query, Axios, React Router, WebSockets.

> Sentiment and impact figures are model-based estimates for research and education. They are not guaranteed
> outcomes and not investment advice. The UI labels **observed** data (prices, returns) and **estimates**
> (sentiment, impact, alerts) differently throughout, and shows data delays, gaps and "too few samples" warnings
> instead of hiding them.

## Run it

You need the backend running first (see the backend README: `alembic upgrade head`, `python -m scripts.seed_reference_data`,
`uvicorn app.main:app --reload`). Load some data with `python -m scripts.fetch_prices` and `python -m scripts.ingest_news`
(or use the **Administrator tools** card in Settings).

```powershell
cd frontend
npm install
npm run dev            # http://localhost:5173
```

The dev server proxies `/api` and `/ws` to `http://127.0.0.1:8000`, so there is nothing to configure and no CORS to set up.

| Command | What it does |
|---|---|
| `npm run dev` | Dev server with hot reload |
| `npm run build` | Type-check and produce `dist/` |
| `npm run preview` | Serve the production build locally |
| `npm run typecheck` | `tsc -b` only |
| `npm run lint` | oxlint |
| `npm run gen:api` | Regenerate API types from `openapi.json` (see below) |

### Configuration (environment variables, read by Vite)

| Variable | Default | Purpose |
|---|---|---|
| `VITE_API_BASE_URL` | *(empty = same origin)* | Backend origin for a production build served from another host, e.g. `https://api.example.com`. Add that origin to the backend's `CORS_ORIGINS`; WebSocket origins are checked against the same list |
| `VITE_DEV_PROXY_TARGET` | `http://127.0.0.1:8000` | Where the dev server forwards `/api` and `/ws` |

Put them in `frontend/.env.local` (not committed).

### Production

`npm run build` writes static files to `dist/`. Serve them from any static host or reverse proxy, and forward `/api` and
`/ws` to the backend (or set `VITE_API_BASE_URL`). Single-page routing needs a fallback to `index.html`.

## Strongly typed API

`src/api/schema.d.ts` is generated from the backend's OpenAPI schema, so response and request shapes cannot drift silently:

```powershell
cd backend;  python -m scripts.export_openapi          # writes ../frontend/openapi.json
cd ../frontend; npm run gen:api                         # regenerates src/api/schema.d.ts
npm run typecheck                                       # the compiler now flags any breaking change
```

`src/api/types.ts` gives the schemas short names; `src/api/queries.ts` has one typed TanStack Query hook per endpoint
(pagination uses `keepPreviousData`, so tables do not flash while changing page).

## What is in it

| Page | Route | Notes |
|---|---|---|
| Dashboard | `/` | Market status, benchmark indices, sector index tiles, breadth and movers, market news sentiment, latest news, live high-impact feed |
| News | `/news` | Search, source / sentiment / ticker / sector / date filters, sorting, pagination. Filters live in the URL, so views can be bookmarked |
| Article | `/news/:id` | Sentiment with probabilities and a score breakdown, impact estimate, detected companies and sectors |
| Stocks | `/stocks`, `/stocks/:ticker` | Price chart (daily, 1 hour, 15 min), data-quality warnings, historical returns, news, sentiment timeline, impact estimates |
| Sectors | `/sectors`, `/sectors/:slug` | Sector sentiment, impact estimates, members |
| Events | `/events` | The 21 event types, filterable, with how each article was classified |
| Validation | `/backtest` | How prices actually moved after news: abnormal return, accuracy with confidence interval and p-value, false positives against a chance baseline, reliability flags, worked examples |
| Watchlists | `/watchlists`, `/watchlists/:id` | Create, add / remove stocks and sectors, watchlist news, sentiment history and flagged changes |
| Alerts | `/alerts` | Rule builder for all six triggers, notification history with per-channel delivery status, test notifications |
| Settings | `/settings` | Profile (name, Telegram chat id), system status, news-source health, administrator tools |

Pages that need an account (watchlists, alerts, settings) redirect to the login page.

### Real-time updates

One WebSocket (`/ws/market-updates`) is opened for the whole app (`src/realtime/`). It reconnects with exponential backoff,
authenticates with your token when you are logged in so **private alerts** arrive as toasts and refresh the notification
list, and shows public high-impact news on the dashboard. A status dot in the header shows whether it is connected.
The notification list on the Alerts page is the reliable record: the WebSocket only reaches you while a tab is open.

### Good to know

- All timestamps arrive as UTC and are displayed in IST (`Asia/Kolkata`) (`src/lib/format.ts`).
- The sign-in token is kept in `localStorage`. That is convenient for a local tool, but any script injected into the page
  could read it, so log out on shared machines. React escapes all rendered text; nothing here uses `dangerouslySetInnerHTML`.
- The API does not say whether a user is an administrator. The admin actions (fetch news, refresh prices, run a
  backtest, evaluate alerts) are always shown, and a non-admin simply gets the server's "not enough permissions" message.
- There are no frontend tests by request; `npm run typecheck` and `npm run build` are the checks.
- The backend's `GET /api/v1/analytics` from the original brief does not exist yet, so there is no dedicated analytics
  page. The dashboard, validation and sentiment views cover the same ground using existing endpoints.

## Structure

```
src/
  api/          client.ts (Axios, auth header, error normalisation), queries.ts (typed hooks), types.ts, schema.d.ts (generated)
  auth/         login state, token storage, route guard
  realtime/     the WebSocket provider
  components/   layout, cards, badges, charts, article / impact widgets, toasts
  pages/        one file per route (lazy loaded)
  lib/          IST and number formatting, constants (colours, trigger help text)
  hooks/        URL-synced filters, debounce
```
