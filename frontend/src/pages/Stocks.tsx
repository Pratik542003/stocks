import { Link } from 'react-router-dom'

import { useSectors, useStocks } from '@/api/queries'
import { Chip } from '@/components/badges'
import { SearchBox } from '@/components/SearchBox'
import { EmptyState, ErrorState, PageHeader, Pagination, Spinner } from '@/components/ui'
import { useUrlParams } from '@/hooks/useUrlParams'

const INDICES = [
  { value: 'NIFTY50', label: 'NIFTY 50' },
  { value: 'NIFTYBANK', label: 'NIFTY Bank' },
  { value: 'SENSEX', label: 'SENSEX' },
] as const

export default function Stocks() {
  const url = useUrlParams()
  const sectors = useSectors()
  const index = url.get('index') as '' | 'NIFTY50' | 'NIFTYBANK' | 'SENSEX'
  const query = useStocks({ q: url.get('q'), sector: url.get('sector'), index, page: url.getInt('page', 1), page_size: 24 })

  return (
    <>
      <PageHeader
        title="Stocks"
        subtitle="The tracked universe: companies in the NIFTY 50, NIFTY Bank and SENSEX, each listed once however many indices it belongs to."
      />
      <div className="card card-pad mb-4 grid gap-3 sm:grid-cols-3">
        <SearchBox label="Search" value={url.get('q')} onChange={(q) => url.set({ q })} placeholder="Ticker or company name…" />
        <label>
          <span className="label">Sector</span>
          <select className="input" value={url.get('sector')} onChange={(e) => url.set({ sector: e.target.value })}>
            <option value="">All sectors</option>
            {sectors.data?.map((s) => (
              <option key={s.slug} value={s.slug}>
                {s.name} ({s.company_count})
              </option>
            ))}
          </select>
        </label>
        <label>
          <span className="label">Index</span>
          <select className="input" value={index} onChange={(e) => url.set({ index: e.target.value })}>
            <option value="">All indices</option>
            {INDICES.map((i) => (
              <option key={i.value} value={i.value}>
                {i.label}
              </option>
            ))}
          </select>
        </label>
      </div>

      {query.isPending && <Spinner />}
      {query.error && <ErrorState error={query.error} onRetry={() => void query.refetch()} />}
      {query.data &&
        (query.data.items.length === 0 ? (
          <EmptyState title="No stocks match" hint="Try a different search or clear the filters. Run scripts.seed_reference_data if the universe is empty." />
        ) : (
          <div className={query.isPlaceholderData ? 'opacity-60' : ''}>
            <div className="card overflow-x-auto">
              <table className="min-w-full divide-y divide-slate-100">
                <thead className="bg-slate-50">
                  <tr>
                    <th className="th">Ticker</th>
                    <th className="th">Company</th>
                    <th className="th">Sector</th>
                    <th className="th">Indices</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-slate-100">
                  {query.data.items.map((s) => (
                    <tr key={s.ticker} className="hover:bg-slate-50">
                      <td className="td font-semibold">
                        <Link to={`/stocks/${s.ticker}`} className="text-brand-700 hover:underline">
                          {s.ticker}
                        </Link>
                      </td>
                      <td className="td text-slate-700">{s.name}</td>
                      <td className="td">
                        {s.sector ? (
                          <Link to={`/sectors/${s.sector.slug}`} className="text-slate-600 hover:text-brand-700 hover:underline">
                            {s.sector.name}
                          </Link>
                        ) : (
                          '–'
                        )}
                      </td>
                      <td className="td">
                        <span className="flex flex-wrap gap-1">
                          {s.indices.map((i) => (
                            <Chip key={i}>{i}</Chip>
                          ))}
                        </span>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
            <Pagination page={query.data.page} pages={query.data.pages} total={query.data.total} noun="stock" onPage={(p) => url.set({ page: p })} />
          </div>
        ))}
    </>
  )
}
