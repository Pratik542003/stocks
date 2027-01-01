import { useState } from 'react'
import { Link, useParams } from 'react-router-dom'

import { useStock, useStockImpact, useStockNews, useStockPrices, useStockSentiment } from '@/api/queries'
import type { Performance, PriceInterval, StockDetail as StockDetailType } from '@/api/types'
import { AddToWatchlist } from '@/components/AddToWatchlist'
import { ArticleCard } from '@/components/ArticleCard'
import { AssessmentList } from '@/components/Assessments'
import { Chip, DataStatusBadge, EstimateTag, ObservedTag, Pill } from '@/components/badges'
import { PriceChart } from '@/components/charts'
import { TimelineSummary } from '@/components/TimelineSummary'
import { Async, Card, EmptyState, ErrorState, Notice, PageHeader, Pagination, Segmented, Spinner, Stat, Tabs } from '@/components/ui'
import { PRICE_INTERVALS } from '@/lib/constants'
import { changeClass, fmtPct, fmtPrice, formatDate } from '@/lib/format'
import { useUrlParams } from '@/hooks/useUrlParams'

type Tab = 'price' | 'news' | 'sentiment' | 'impact'

const RETURNS: [string, string][] = [
  ['1d', '1 day'],
  ['5d', '5 days'],
  ['1m', '1 month'],
  ['3m', '3 months'],
  ['6m', '6 months'],
  ['1y', '1 year'],
]

function PerformanceCard({ p }: { p: Performance }) {
  if (p.bars_used === 0) return null
  return (
    <Card title="Historical performance" subtitle="Adjusted close; what already happened, not a forecast" actions={<ObservedTag />}>
      <div className="grid grid-cols-2 gap-4 sm:grid-cols-4 lg:grid-cols-6">
        {RETURNS.map(([key, label]) => {
          const v = p.returns_pct[key] as number | null
          return <Stat key={key} label={label} value={<span className={changeClass(v)}>{fmtPct(v, 2)}</span>} />
        })}
      </div>
      <dl className="mt-4 grid grid-cols-2 gap-4 border-t border-slate-100 pt-4 sm:grid-cols-4">
        <Stat label="Year to date" value={<span className={changeClass(p.ytd_return_pct)}>{fmtPct(p.ytd_return_pct)}</span>} />
        <Stat label="52-week high (close)" value={fmtPrice(p.high_52w)} />
        <Stat label="52-week low (close)" value={fmtPrice(p.low_52w)} />
        <Stat label="30-day volatility" value={p.volatility_30d_pct === null || p.volatility_30d_pct === undefined ? '–' : `${p.volatility_30d_pct.toFixed(1)}%`} sub="annualised" />
      </dl>
      <p className="mt-3 text-xs text-slate-400">A window shows “–” when there is too little history or the data has gaps.</p>
    </Card>
  )
}

function PriceTab({ ticker }: { ticker: string }) {
  const [interval, setInterval] = useState<PriceInterval>('1d')
  const [days, setDays] = useState(365)
  const cfg = PRICE_INTERVALS.find((i) => i.value === interval) ?? PRICE_INTERVALS[0]
  const range = (cfg.ranges as readonly number[]).includes(days) ? days : cfg.ranges[Math.min(2, cfg.ranges.length - 1)]
  const query = useStockPrices(ticker, interval, range)

  return (
    <div className="space-y-5">
      <Card
        title={
          <span className="flex items-center gap-2">
            Price history <ObservedTag />
          </span>
        }
        actions={
          <div className="flex flex-wrap gap-2">
            <Segmented
              label="Interval"
              value={interval}
              onChange={(v) => {
                setInterval(v)
                setDays(PRICE_INTERVALS.find((i) => i.value === v)?.ranges[2] ?? 30)
              }}
              options={PRICE_INTERVALS.map((i) => ({ value: i.value as PriceInterval, label: i.label }))}
            />
            <Segmented label="Range" value={range} onChange={setDays} options={cfg.ranges.map((d) => ({ value: d, label: `${d}d` }))} />
          </div>
        }
      >
        {query.isPending && <Spinner />}
        {query.error && <ErrorState error={query.error} onRetry={() => void query.refetch()} />}
        {query.data && (
          <div className={query.isPlaceholderData ? 'opacity-60' : ''}>
            <div className="mb-3 flex flex-wrap items-center gap-2">
              <DataStatusBadge data={query.data.data} />
              <span className="text-xs text-slate-500">{query.data.data.note}</span>
            </div>
            {query.data.data.warnings?.map((w) => (
              <div key={w} className="mb-2">
                <Notice tone="warn">{w}</Notice>
              </div>
            ))}
            {query.data.bars.length === 0 ? (
              <EmptyState
                title="No prices stored for this range"
                hint={
                  interval === '1d' ? (
                    <>
                      Load prices with <code className="rounded bg-slate-100 px-1">python -m scripts.fetch_prices</code>.
                    </>
                  ) : (
                    <>
                      Intraday bars are fetched on request: <code className="rounded bg-slate-100 px-1">python -m scripts.fetch_prices --interval {interval} --days 30</code>.
                    </>
                  )
                }
              />
            ) : (
              <PriceChart bars={query.data.bars} interval={interval} />
            )}
            <p className="mt-2 text-xs text-slate-400">{query.data.disclaimer}</p>
          </div>
        )}
      </Card>
      {query.data?.performance && interval === '1d' && <PerformanceCard p={query.data.performance} />}
    </div>
  )
}

function NewsTab({ ticker }: { ticker: string }) {
  const [page, setPage] = useState(1)
  const query = useStockNews(ticker, page)
  return (
    <Async query={query}>
      {(data) =>
        data.items.length === 0 ? (
          <EmptyState title={`No news mentions ${ticker} yet`} hint="Mentions are detected after news is ingested and analysed." />
        ) : (
          <div className={query.isPlaceholderData ? 'opacity-60' : ''}>
            <div className="space-y-2.5">
              {data.items.map((a) => (
                <div key={a.id}>
                  <ArticleCard article={a} />
                  <p className="-mt-1 px-1 pt-1 text-xs text-slate-400">
                    Relevance to {ticker}: {(a.relevance * 100).toFixed(0)}% · matched by {a.match_type.replace('_', ' ')}
                  </p>
                </div>
              ))}
            </div>
            <Pagination page={data.page} pages={data.pages} total={data.total} noun="article" onPage={setPage} />
          </div>
        )
      }
    </Async>
  )
}

function SentimentTab({ ticker }: { ticker: string }) {
  const [days, setDays] = useState(30)
  const query = useStockSentiment(ticker, days)
  return (
    <Card
      title={
        <span className="flex items-center gap-2">
          News sentiment <EstimateTag>Model reading</EstimateTag>
        </span>
      }
      subtitle="The tone of coverage about this stock, relevance-weighted. Separate from how the price moved."
      actions={
        <Segmented
          label="Window"
          value={days}
          onChange={setDays}
          options={[
            { value: 7, label: '7d' },
            { value: 30, label: '30d' },
            { value: 90, label: '90d' },
          ]}
        />
      }
    >
      <Async query={query}>{(t) => <TimelineSummary timeline={t} />}</Async>
    </Card>
  )
}

function ImpactTab({ ticker }: { ticker: string }) {
  const [days, setDays] = useState(30)
  const [page, setPage] = useState(1)
  const query = useStockImpact(ticker, days, page)
  return (
    <Card
      title={
        <span className="flex items-center gap-2">
          Estimated impact of recent news <EstimateTag />
        </span>
      }
      subtitle="Rule-based expectations per article, not price forecasts. Compare with the observed price chart."
      actions={
        <Segmented
          label="Window"
          value={days}
          onChange={(d) => {
            setDays(d)
            setPage(1)
          }}
          options={[
            { value: 7, label: '7d' },
            { value: 30, label: '30d' },
            { value: 90, label: '90d' },
          ]}
        />
      }
    >
      <Async query={query}>
        {(data) =>
          data.items.length === 0 ? (
            <EmptyState title="No impact estimates in this window" />
          ) : (
            <div className={query.isPlaceholderData ? 'opacity-60' : ''}>
              <AssessmentList items={data.items} />
              <Pagination page={data.page} pages={data.pages} total={data.total} noun="estimate" onPage={setPage} />
            </div>
          )
        }
      </Async>
    </Card>
  )
}

function Header({ stock }: { stock: StockDetailType }) {
  return (
    <PageHeader
      title={
        <span className="flex flex-wrap items-baseline gap-x-3">
          {stock.ticker}
          <span className="text-base font-normal text-slate-500">{stock.name}</span>
        </span>
      }
      subtitle={
        <span className="flex flex-wrap items-center gap-2">
          {stock.sector && (
            <Link to={`/sectors/${stock.sector.slug}`} className="font-medium text-brand-700 hover:underline">
              {stock.sector.name}
            </Link>
          )}
          {stock.indices.map((i) => (
            <Chip key={i}>{i}</Chip>
          ))}
          {stock.isin && <span className="text-xs text-slate-400">ISIN {stock.isin}</span>}
          {!stock.is_active && <Pill className="bg-amber-100 text-amber-900 ring-amber-300">left the tracked universe</Pill>}
        </span>
      }
      actions={<AddToWatchlist ticker={stock.ticker} />}
    />
  )
}

export default function StockDetailPage() {
  const { ticker = '' } = useParams()
  const symbol = ticker.toUpperCase()
  const url = useUrlParams()
  const tab = (url.get('tab', 'price') as Tab) || 'price'
  const query = useStock(symbol)
  const daily = useStockPrices(symbol, '1d', 30)
  const last = daily.data?.bars[daily.data.bars.length - 1]

  return (
    <Async query={query}>
      {(stock) => (
        <>
          <Link to="/stocks" className="btn-ghost mb-2 -ml-2">
            ← All stocks
          </Link>
          <Header stock={stock} />
          {last && daily.data && (
            <div className="card card-pad mb-5 flex flex-wrap items-center gap-x-6 gap-y-2">
              <div>
                <p className="text-xs uppercase tracking-wide text-slate-500">Last close</p>
                <p className="text-2xl font-semibold tabular-nums">₹{fmtPrice(last.close)}</p>
              </div>
              <div>
                <p className="text-xs uppercase tracking-wide text-slate-500">Day change</p>
                <p className={`text-lg font-semibold tabular-nums ${changeClass(last.pct_change)}`}>{fmtPct(last.pct_change)}</p>
              </div>
              <div className="flex flex-col items-start gap-1">
                <DataStatusBadge data={daily.data.data} />
                <span className="text-xs text-slate-400">bar for {formatDate(last.ts)}</span>
              </div>
              <ObservedTag />
            </div>
          )}
          <Tabs
            value={tab}
            onChange={(t) => url.set({ tab: t === 'price' ? '' : t })}
            tabs={[
              { value: 'price', label: 'Price' },
              { value: 'news', label: 'News' },
              { value: 'sentiment', label: 'Sentiment' },
              { value: 'impact', label: 'Impact estimates' },
            ]}
          />
          {tab === 'price' && <PriceTab ticker={symbol} />}
          {tab === 'news' && <NewsTab ticker={symbol} />}
          {tab === 'sentiment' && <SentimentTab ticker={symbol} />}
          {tab === 'impact' && <ImpactTab ticker={symbol} />}
        </>
      )}
    </Async>
  )
}
