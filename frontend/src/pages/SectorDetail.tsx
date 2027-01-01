import { useState } from 'react'
import { Link, useParams } from 'react-router-dom'

import { useSectorImpact, useSectorSentiment, useSectors, useStocks } from '@/api/queries'
import { AddToWatchlist } from '@/components/AddToWatchlist'
import { AssessmentList } from '@/components/Assessments'
import { EstimateTag } from '@/components/badges'
import { TimelineSummary } from '@/components/TimelineSummary'
import { Async, Card, EmptyState, PageHeader, Pagination, Segmented, Spinner, Tabs } from '@/components/ui'
import { useUrlParams } from '@/hooks/useUrlParams'

type Tab = 'sentiment' | 'impact' | 'stocks'

const WINDOWS = [
  { value: 7, label: '7d' },
  { value: 30, label: '30d' },
  { value: 90, label: '90d' },
]

function SentimentTab({ slug }: { slug: string }) {
  const [days, setDays] = useState(30)
  const query = useSectorSentiment(slug, days)
  return (
    <Card
      title={
        <span className="flex items-center gap-2">
          Sector news sentiment <EstimateTag>Model reading</EstimateTag>
        </span>
      }
      subtitle="Tone of coverage tagged to this sector. Not a price indicator."
      actions={<Segmented label="Window" value={days} onChange={setDays} options={WINDOWS} />}
    >
      <Async query={query}>{(t) => <TimelineSummary timeline={t} />}</Async>
    </Card>
  )
}

function ImpactTab({ slug }: { slug: string }) {
  const [days, setDays] = useState(30)
  const [page, setPage] = useState(1)
  const query = useSectorImpact(slug, days, page)
  return (
    <Card
      title={
        <span className="flex items-center gap-2">
          Estimated impact on this sector <EstimateTag />
        </span>
      }
      subtitle="Rules map events (rates, crude oil, budget…) to sectors. These are expectations, not forecasts."
      actions={
        <Segmented
          label="Window"
          value={days}
          onChange={(d) => {
            setDays(d)
            setPage(1)
          }}
          options={WINDOWS}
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

function StocksTab({ slug }: { slug: string }) {
  const query = useStocks({ sector: slug, page: 1, page_size: 100 })
  if (query.isPending) return <Spinner />
  const items = query.data?.items ?? []
  if (items.length === 0) return <EmptyState title="No tracked stocks in this sector" />
  return (
    <div className="card overflow-x-auto">
      <table className="min-w-full divide-y divide-slate-100">
        <thead className="bg-slate-50">
          <tr>
            <th className="th">Ticker</th>
            <th className="th">Company</th>
            <th className="th">NSE industry</th>
          </tr>
        </thead>
        <tbody className="divide-y divide-slate-100">
          {items.map((s) => (
            <tr key={s.ticker} className="hover:bg-slate-50">
              <td className="td font-semibold">
                <Link to={`/stocks/${s.ticker}`} className="text-brand-700 hover:underline">
                  {s.ticker}
                </Link>
              </td>
              <td className="td">{s.name}</td>
              <td className="td text-slate-500">{s.nse_industry ?? '–'}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  )
}

export default function SectorDetail() {
  const { slug = '' } = useParams()
  const url = useUrlParams()
  const tab = (url.get('tab', 'sentiment') as Tab) || 'sentiment'
  const sectors = useSectors()

  return (
    <Async query={sectors}>
      {(all) => {
        const sector = all.find((s) => s.slug === slug)
        if (!sector) return <EmptyState title="Sector not found" action={<Link className="btn-secondary" to="/sectors">All sectors</Link>} />
        return (
          <>
            <Link to="/sectors" className="btn-ghost mb-2 -ml-2">
              ← All sectors
            </Link>
            <PageHeader
              title={sector.name}
              subtitle={sector.description ?? undefined}
              actions={<AddToWatchlist sector={sector.slug} />}
            />
            <Tabs
              value={tab}
              onChange={(t) => url.set({ tab: t === 'sentiment' ? '' : t })}
              tabs={[
                { value: 'sentiment', label: 'Sentiment' },
                { value: 'impact', label: 'Impact estimates' },
                { value: 'stocks', label: `Stocks (${sector.company_count})` },
              ]}
            />
            {tab === 'sentiment' && <SentimentTab slug={slug} />}
            {tab === 'impact' && <ImpactTab slug={slug} />}
            {tab === 'stocks' && <StocksTab slug={slug} />}
          </>
        )
      }}
    </Async>
  )
}
