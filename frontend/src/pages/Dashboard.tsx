import { useState } from 'react'
import { Link } from 'react-router-dom'

import { useMarketOverview, useMarketSentiment, useNews, useSectors } from '@/api/queries'
import type { IndexSnapshot, MarketOverview, Mover } from '@/api/types'
import { DataStatusBadge, EstimateTag, ImpactBadge, ObservedTag } from '@/components/badges'
import { ArticleCard } from '@/components/ArticleCard'
import { TimelineSummary } from '@/components/TimelineSummary'
import { Async, Card, EmptyState, ErrorState, Notice, PageHeader, Segmented, Spinner } from '@/components/ui'
import { changeClass, fmtNumber, fmtPct, fmtPrice, formatDate, formatDateTime, timeAgo } from '@/lib/format'
import { useLive } from '@/realtime/context'

const RETURN_LABELS: [string, string][] = [
  ['1d', '1D'],
  ['5d', '5D'],
  ['1m', '1M'],
  ['3m', '3M'],
]

function IndexCard({ index }: { index: IndexSnapshot }) {
  const up = (index.change_pct ?? 0) >= 0
  return (
    <div className="card card-pad">
      <div className="flex items-start justify-between gap-2">
        <div>
          <p className="text-xs font-medium uppercase tracking-wide text-slate-500">{index.name}</p>
          <p className="mt-1 text-2xl font-semibold tabular-nums text-slate-900">{fmtPrice(index.last_close)}</p>
        </div>
        <DataStatusBadge data={index.data} />
      </div>
      <p className={`mt-1 text-sm font-medium tabular-nums ${changeClass(index.change_pct)}`}>
        <span aria-hidden>{index.change_pct === null ? '' : up ? '▲' : '▼'}</span> {fmtNumber(index.change, 2)} ({fmtPct(index.change_pct)})
        {index.is_partial && <span className="ml-2 text-xs font-normal text-amber-700">session in progress</span>}
      </p>
      <dl className="mt-3 grid grid-cols-4 gap-2 border-t border-slate-100 pt-3 text-xs">
        {RETURN_LABELS.map(([key, label]) => (
          <div key={key}>
            <dt className="text-slate-400">{label}</dt>
            <dd className={`font-medium tabular-nums ${changeClass(index.returns_pct[key] as number | null)}`}>{fmtPct(index.returns_pct[key] as number | null, 1)}</dd>
          </div>
        ))}
      </dl>
    </div>
  )
}

function SectorTiles({ sectors }: { sectors: IndexSnapshot[] }) {
  const all = useSectors()
  const slugs = new Map((all.data ?? []).map((s) => [s.name, s.slug]))
  if (sectors.length === 0) return <EmptyState title="No sector indices yet" />
  const sorted = [...sectors].sort((a, b) => (b.change_pct ?? -99) - (a.change_pct ?? -99))
  return (
    <div className="grid grid-cols-2 gap-2 sm:grid-cols-3">
      {sorted.map((s) => {
        const pct = s.change_pct
        const tint = pct === null ? 'bg-slate-50' : pct > 0 ? 'bg-emerald-50 border-emerald-100' : pct < 0 ? 'bg-red-50 border-red-100' : 'bg-slate-50'
        const slug = s.sector ? slugs.get(s.sector) : undefined
        const body = (
          <div className={`rounded-lg border p-2.5 ${tint} ${slug ? 'transition hover:shadow-sm' : ''}`}>
            <p className="truncate text-xs font-medium text-slate-600">{s.sector ?? s.name}</p>
            <p className={`text-base font-semibold tabular-nums ${changeClass(pct)}`}>{fmtPct(pct)}</p>
          </div>
        )
        return slug ? (
          <Link key={s.symbol} to={`/sectors/${slug}`} title={`${s.name}: ${fmtPrice(s.last_close)}`}>
            {body}
          </Link>
        ) : (
          <div key={s.symbol}>{body}</div>
        )
      })}
    </div>
  )
}

function BreadthCard({ overview }: { overview: MarketOverview }) {
  const b = overview.breadth
  if (b.with_data === 0) return <p className="text-sm text-slate-500">No stock prices stored for the latest session.</p>
  const pct = (n: number) => `${(n / b.with_data) * 100}%`
  return (
    <div>
      <div className="flex h-3 overflow-hidden rounded-full bg-slate-100" role="img" aria-label={`${b.advancers} advancing, ${b.decliners} declining`}>
        <span className="bg-emerald-500" style={{ width: pct(b.advancers) }} />
        <span className="bg-slate-300" style={{ width: pct(b.unchanged) }} />
        <span className="bg-red-500" style={{ width: pct(b.decliners) }} />
      </div>
      <p className="mt-2 flex flex-wrap gap-x-4 text-sm">
        <span className="text-emerald-600">▲ {b.advancers} advancing</span>
        <span className="text-red-600">▼ {b.decliners} declining</span>
        {b.unchanged > 0 && <span className="text-slate-500">{b.unchanged} unchanged</span>}
      </p>
      <p className="mt-1 text-xs text-slate-400">
        {b.with_data} of {b.universe_size} tracked stocks · session {formatDate(b.session_date ? `${b.session_date}T12:00:00+05:30` : null)}
      </p>
    </div>
  )
}

function Movers({ title, rows }: { title: string; rows: Mover[] }) {
  return (
    <div>
      <h3 className="mb-1 text-xs font-semibold uppercase tracking-wide text-slate-500">{title}</h3>
      {rows.length === 0 ? (
        <p className="text-sm text-slate-400">None</p>
      ) : (
        <ul className="divide-y divide-slate-100">
          {rows.map((m) => (
            <li key={m.ticker} className="flex items-center justify-between py-1.5 text-sm">
              <Link to={`/stocks/${m.ticker}`} className="min-w-0 truncate font-medium text-slate-800 hover:text-brand-700" title={m.name}>
                {m.ticker}
              </Link>
              <span className="ml-2 tabular-nums text-slate-500">{fmtPrice(m.close)}</span>
              <span className={`ml-3 w-16 text-right font-medium tabular-nums ${changeClass(m.change_pct)}`}>{fmtPct(m.change_pct)}</span>
            </li>
          ))}
        </ul>
      )}
    </div>
  )
}

function MarketSentimentCard() {
  const [days, setDays] = useState(7)
  const query = useMarketSentiment(days)
  return (
    <Card
      title={
        <span className="flex items-center gap-2">
          News sentiment across the market <EstimateTag>Model reading</EstimateTag>
        </span>
      }
      subtitle="The tone of tracked-company and event news. It is not a price indicator."
      actions={
        <Segmented
          label="Window"
          value={days}
          onChange={setDays}
          options={[
            { value: 1, label: '24h' },
            { value: 7, label: '7d' },
            { value: 30, label: '30d' },
          ]}
        />
      }
    >
      <Async query={query}>{(t) => <TimelineSummary timeline={t} height={180} />}</Async>
    </Card>
  )
}

function LiveFeed() {
  const { news, status } = useLive()
  return (
    <Card
      title="Live high-impact news"
      subtitle="Pushed over WebSocket as it is analysed"
      actions={<span className="text-xs text-slate-400">{status === 'open' ? 'connected' : status}</span>}
    >
      {news.length === 0 ? (
        <p className="text-sm text-slate-500">
          {status === 'open'
            ? 'Waiting for a high-impact article. New ones appear here the moment they are analysed.'
            : 'Live updates are not connected. The latest news below still loads normally.'}
        </p>
      ) : (
        <ul className="divide-y divide-slate-100">
          {news.slice(0, 6).map((n) => (
            <li key={n.article_id} className="py-2.5 first:pt-0 last:pb-0">
              <div className="flex flex-wrap items-center gap-2">
                <ImpactBadge level={n.impact_level} />
                <EstimateTag />
                <span className="text-xs text-slate-400">{timeAgo(n.published_at)}</span>
              </div>
              <Link to={`/news/${n.article_id}`} className="mt-1 block text-sm font-medium text-slate-900 hover:text-brand-700">
                {n.headline}
              </Link>
              {(n.tickers.length > 0 || n.sectors.length > 0) && <p className="mt-0.5 text-xs text-slate-500">{[...n.tickers, ...n.sectors].join(' · ')}</p>}
            </li>
          ))}
        </ul>
      )}
    </Card>
  )
}

function LatestNews() {
  const query = useNews({ page_size: 6, sort_by: 'published_at', order: 'desc' }, { refetchInterval: 120_000 })
  return (
    <Card title="Latest news" actions={<Link to="/news" className="text-xs font-medium text-brand-700 hover:underline">All news →</Link>} padded={false}>
      <div className="space-y-2 p-3 sm:p-4">
        {query.isPending && <Spinner />}
        {query.error && <ErrorState error={query.error} onRetry={() => void query.refetch()} />}
        {query.data && query.data.items.length === 0 && (
          <EmptyState
            title="No news yet"
            hint={
              <>
                Ingest news with <code className="rounded bg-slate-100 px-1">python -m scripts.ingest_news</code> or, as an admin, use the tools in Settings.
              </>
            }
          />
        )}
        {query.data?.items.map((a) => <ArticleCard key={a.id} article={a} compact />)}
      </div>
    </Card>
  )
}

export default function Dashboard() {
  const overview = useMarketOverview()
  return (
    <>
      <PageHeader
        title="Market overview"
        subtitle="Indian equities: observed prices next to news-based estimates. Tracked universe: NIFTY 50, NIFTY Bank and SENSEX members."
        actions={overview.data && <span className="text-xs text-slate-400">Updated {formatDateTime(overview.data.generated_at)}</span>}
      />

      <Async query={overview} loadingLabel="Loading market data…">
        {(o) => {
          const noPrices = o.benchmarks.every((b) => b.last_close === null)
          return (
            <div className="space-y-5">
              {noPrices && (
                <Notice tone="warn" title="No price data has been loaded yet">
                  Run <code className="rounded bg-amber-100 px-1">python -m scripts.fetch_prices</code> in the backend, or use “Refresh prices” in Settings (admin).
                </Notice>
              )}
              {o.market.calendar_verified === false && (
                <Notice tone="info">Market holidays after 2026 are not in the calendar library, so weekdays are assumed to be trading days.</Notice>
              )}
              {o.benchmarks.some((b) => b.data.status === 'synthetic') && (
                <Notice tone="warn" title="Synthetic demo prices">
                  The backend is using generated sample prices (MARKET_PROVIDER=sample). They are not real market data.
                </Notice>
              )}

              <section aria-label="Benchmark indices">
                <div className="mb-2 flex items-center gap-2">
                  <h2 className="text-sm font-semibold text-slate-700">Benchmarks</h2>
                  <ObservedTag />
                </div>
                <div className="grid gap-3 md:grid-cols-3">
                  {o.benchmarks.map((b) => (
                    <IndexCard key={b.symbol} index={b} />
                  ))}
                </div>
              </section>

              <div className="grid gap-5 lg:grid-cols-5">
                <Card className="lg:col-span-3" title="Sector indices" subtitle="Latest session change">
                  <SectorTiles sectors={o.sectors} />
                </Card>
                <Card className="lg:col-span-2" title="Market breadth and movers" subtitle="Tracked stocks only">
                  <div className="space-y-4">
                    <BreadthCard overview={o} />
                    <div className="grid grid-cols-2 gap-4">
                      <Movers title="Top gainers" rows={o.top_gainers} />
                      <Movers title="Top losers" rows={o.top_losers} />
                    </div>
                  </div>
                </Card>
              </div>

              <p className="text-xs text-slate-400">{o.disclaimer}</p>
            </div>
          )
        }}
      </Async>

      <div className="mt-5 space-y-5">
        <MarketSentimentCard />
        <div className="grid gap-5 lg:grid-cols-5">
          <div className="lg:col-span-3">
            <LatestNews />
          </div>
          <div className="lg:col-span-2">
            <LiveFeed />
          </div>
        </div>
      </div>
    </>
  )
}
