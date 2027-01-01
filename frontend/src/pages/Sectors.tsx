import { Link } from 'react-router-dom'

import { useSectors } from '@/api/queries'
import { Chip } from '@/components/badges'
import { Async, EmptyState, PageHeader } from '@/components/ui'

export default function Sectors() {
  const query = useSectors()
  return (
    <>
      <PageHeader
        title="Sectors"
        subtitle="The 16 sectors the brief asks for plus three that NIFTY/SENSEX members need. Sector news sentiment and estimated impact are available for each."
      />
      <Async query={query}>
        {(sectors) =>
          sectors.length === 0 ? (
            <EmptyState title="No sectors" hint="Run python -m scripts.seed_reference_data in the backend." />
          ) : (
            <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-3">
              {sectors.map((s) => (
                <Link key={s.slug} to={`/sectors/${s.slug}`} className="card card-pad block transition hover:border-brand-500 hover:shadow">
                  <div className="flex items-start justify-between gap-2">
                    <h2 className="font-semibold text-slate-900">{s.name}</h2>
                    {s.index_symbol && <Chip title="Has a sector price index">index</Chip>}
                  </div>
                  {s.description && <p className="mt-1 line-clamp-2 text-sm text-slate-500">{s.description}</p>}
                  <p className="mt-3 flex gap-4 text-xs text-slate-500">
                    <span>
                      <b className="text-slate-800">{s.company_count}</b> stocks
                    </span>
                    <span>
                      <b className="text-slate-800">{s.article_count}</b> articles
                    </span>
                  </p>
                </Link>
              ))}
            </div>
          )
        }
      </Async>
    </>
  )
}
