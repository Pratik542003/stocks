import { useEvents, useEventTypes } from '@/api/queries'
import { ArticleCard } from '@/components/ArticleCard'
import { Chip, EstimateTag, Pill } from '@/components/badges'
import { Async, Card, EmptyState, ErrorState, PageHeader, Pagination, Spinner } from '@/components/ui'
import { useUrlParams } from '@/hooks/useUrlParams'
import { fmtRatio } from '@/lib/format'

export default function Events() {
  const url = useUrlParams()
  const selected = url.get('type')
  const page = url.getInt('page', 1)
  const types = useEventTypes()
  const events = useEvents(selected, page)
  const info = types.data?.find((t) => t.event_type === selected)

  return (
    <>
      <PageHeader
        title="Events"
        subtitle="News is classified into 21 event types by rules plus embeddings. Each classification records what the event did (for example a rate cut versus a hike), since that is what drives the estimated market effect."
      />

      <Card title="Event types" subtitle="Click one to filter" className="mb-5">
        <Async query={types}>
          {(all) => (
            <div className="flex flex-wrap gap-2">
              <button
                onClick={() => url.set({ type: '' })}
                className={`rounded-full border px-3 py-1 text-xs font-medium transition ${!selected ? 'border-brand-600 bg-brand-600 text-white' : 'border-slate-300 bg-white text-slate-700 hover:bg-slate-50'}`}
              >
                All events
              </button>
              {all.map((t) => (
                <button
                  key={t.event_type}
                  onClick={() => url.set({ type: t.event_type })}
                  aria-pressed={selected === t.event_type}
                  className={`rounded-full border px-3 py-1 text-xs font-medium transition ${selected === t.event_type ? 'border-brand-600 bg-brand-600 text-white' : 'border-slate-300 bg-white text-slate-700 hover:bg-slate-50'}`}
                >
                  {t.event_type}
                  <span className={`ml-1.5 ${selected === t.event_type ? 'text-white/80' : 'text-slate-400'}`}>{t.article_count}</span>
                </button>
              ))}
            </div>
          )}
        </Async>
        {info && (
          <div className="mt-4 rounded-lg bg-slate-50 p-3 text-sm text-slate-600">
            <p>{info.description}</p>
            <p className="mt-2 flex flex-wrap items-center gap-2 text-xs">
              <Chip>{info.scope}</Chip>
              <span>Importance {fmtRatio(info.importance)}</span>
              <span>· typical horizon {info.typical_horizon}</span>
              {info.variants.length > 0 && (
                <span>
                  · variants: {info.variants.join(', ')} <span className="text-slate-400">({info.variant_description})</span>
                </span>
              )}
            </p>
          </div>
        )}
      </Card>

      {events.isPending && <Spinner />}
      {events.error && <ErrorState error={events.error} onRetry={() => void events.refetch()} />}
      {events.data &&
        (events.data.items.length === 0 ? (
          <EmptyState title="No classified events" hint="Events appear after news is ingested and run through scripts.assess_impact (or the scheduler)." />
        ) : (
          <div className={events.isPlaceholderData ? 'opacity-60' : ''}>
            <div className="space-y-3">
              {events.data.items.map((e) => (
                <div key={`${e.article.id}-${e.event_type}`}>
                  <div className="mb-1 flex flex-wrap items-center gap-2 px-1 text-xs">
                    <Chip className="bg-brand-50 font-medium text-brand-700">{e.event_type}</Chip>
                    {e.variant && <Chip>{e.variant}</Chip>}
                    <span className="text-slate-500">confidence {fmtRatio(e.confidence)}</span>
                    <span className="text-slate-400">via {e.method}</span>
                    {e.magnitude !== null && <span className="text-slate-500">size ≈ {fmtRatio(e.magnitude)} of scale</span>}
                    {e.is_hedged && (
                      <Pill className="bg-amber-50 text-amber-800 ring-amber-200" title="Reported as an expectation (“may”, “likely”), not as a fact">
                        expectation
                      </Pill>
                    )}
                    {!e.is_primary && <span className="text-slate-400">secondary</span>}
                    <EstimateTag>Classification</EstimateTag>
                  </div>
                  <ArticleCard article={e.article} compact />
                </div>
              ))}
            </div>
            <Pagination page={events.data.page} pages={events.data.pages} total={events.data.total} noun="event" onPage={(p) => url.set({ page: p })} />
          </div>
        ))}
    </>
  )
}
