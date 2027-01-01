import { useNews, useNewsSources, useSectors } from '@/api/queries'
import type { SentimentLabel } from '@/api/types'
import { ArticleCard } from '@/components/ArticleCard'
import { SearchBox } from '@/components/SearchBox'
import { EmptyState, ErrorState, PageHeader, Pagination, Spinner } from '@/components/ui'
import { SENTIMENTS } from '@/lib/constants'
import { useUrlParams } from '@/hooks/useUrlParams'

const SORTS = [
  { value: 'published_at', label: 'Newest published' },
  { value: 'impact_score', label: 'Highest impact score' },
  { value: 'sentiment_score', label: 'Sentiment score' },
  { value: 'fetched_at', label: 'Recently fetched' },
] as const

export default function News() {
  const url = useUrlParams()
  const sources = useNewsSources()
  const sectors = useSectors()

  const sortBy = url.get('sort_by', 'published_at') as (typeof SORTS)[number]['value']
  const order = url.get('order', 'desc') as 'asc' | 'desc'
  const page = url.getInt('page', 1)

  const query = useNews({
    q: url.get('q'),
    source: url.get('source'),
    sentiment: url.get('sentiment') as SentimentLabel | '',
    ticker: url.get('ticker').toUpperCase(),
    sector: url.get('sector'),
    published_from: url.get('from') ? `${url.get('from')}T00:00:00+05:30` : undefined,
    published_to: url.get('to') ? `${url.get('to')}T23:59:59+05:30` : undefined,
    include_sample: url.get('sample') === '1',
    sort_by: sortBy,
    order,
    page,
    page_size: 15,
  })

  const anyFilter = ['q', 'source', 'sentiment', 'ticker', 'sector', 'from', 'to', 'sample'].some((k) => url.get(k))

  return (
    <>
      <PageHeader
        title="News"
        subtitle="Financial news from public feeds and regulators, with model-estimated sentiment, detected companies and estimated impact. Duplicate coverage is hidden."
      />

      <div className="card card-pad mb-4">
        <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
          <SearchBox value={url.get('q')} onChange={(q) => url.set({ q })} placeholder="Title or summary…" className="lg:col-span-2" />
          <label>
            <span className="label">Source</span>
            <select className="input" value={url.get('source')} onChange={(e) => url.set({ source: e.target.value })}>
              <option value="">All sources</option>
              {sources.data?.map((s) => (
                <option key={s.slug} value={s.slug}>
                  {s.name}
                </option>
              ))}
            </select>
          </label>
          <label>
            <span className="label">Sentiment</span>
            <select className="input" value={url.get('sentiment')} onChange={(e) => url.set({ sentiment: e.target.value })}>
              <option value="">Any</option>
              {SENTIMENTS.map((s) => (
                <option key={s}>{s}</option>
              ))}
            </select>
          </label>
          <SearchBox label="Stock ticker" value={url.get('ticker')} onChange={(ticker) => url.set({ ticker })} placeholder="e.g. TCS" />
          <label>
            <span className="label">Sector</span>
            <select className="input" value={url.get('sector')} onChange={(e) => url.set({ sector: e.target.value })}>
              <option value="">All sectors</option>
              {sectors.data?.map((s) => (
                <option key={s.slug} value={s.slug}>
                  {s.name}
                </option>
              ))}
            </select>
          </label>
          <label>
            <span className="label">Published from (IST)</span>
            <input className="input" type="date" value={url.get('from')} max={url.get('to') || undefined} onChange={(e) => url.set({ from: e.target.value })} />
          </label>
          <label>
            <span className="label">Published to (IST)</span>
            <input className="input" type="date" value={url.get('to')} min={url.get('from') || undefined} onChange={(e) => url.set({ to: e.target.value })} />
          </label>
        </div>
        <div className="mt-3 flex flex-wrap items-end justify-between gap-3">
          <div className="flex flex-wrap items-end gap-3">
            <label>
              <span className="label">Sort by</span>
              <select className="input" value={sortBy} onChange={(e) => url.set({ sort_by: e.target.value })}>
                {SORTS.map((s) => (
                  <option key={s.value} value={s.value}>
                    {s.label}
                  </option>
                ))}
              </select>
            </label>
            <label>
              <span className="label">Order</span>
              <select className="input" value={order} onChange={(e) => url.set({ order: e.target.value })}>
                <option value="desc">Descending</option>
                <option value="asc">Ascending</option>
              </select>
            </label>
            <label className="mb-1.5 flex items-center gap-2 text-sm text-slate-600">
              <input type="checkbox" checked={url.get('sample') === '1'} onChange={(e) => url.set({ sample: e.target.checked ? '1' : '' })} />
              Include sample fixtures
            </label>
          </div>
          {anyFilter && (
            <button
              className="btn-ghost"
              onClick={() => url.set({ q: '', source: '', sentiment: '', ticker: '', sector: '', from: '', to: '', sample: '' })}
            >
              Clear filters
            </button>
          )}
        </div>
      </div>

      {query.isPending && <Spinner />}
      {query.error && <ErrorState error={query.error} onRetry={() => void query.refetch()} />}
      {query.data && (
        <div className={query.isPlaceholderData ? 'opacity-60 transition' : 'transition'}>
          {query.data.items.length === 0 ? (
            <EmptyState
              title="No articles match"
              hint={anyFilter ? 'Try removing a filter or widening the date range.' : 'No news has been ingested yet. Run scripts.ingest_news in the backend.'}
            />
          ) : (
            <div className="space-y-2.5">
              {query.data.items.map((a) => (
                <ArticleCard key={a.id} article={a} />
              ))}
            </div>
          )}
          <Pagination page={query.data.page} pages={query.data.pages} total={query.data.total} noun="article" onPage={(p) => url.set({ page: p })} />
        </div>
      )}
    </>
  )
}
