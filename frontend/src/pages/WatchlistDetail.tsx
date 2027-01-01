import { useState } from 'react'
import { Link, useNavigate, useParams } from 'react-router-dom'

import { errorMessage } from '@/api/client'
import {
  useAddWatchlistItem,
  useAlerts,
  useDeleteWatchlist,
  useRemoveWatchlistItem,
  useUpdateWatchlist,
  useWatchlist,
  useWatchlistNews,
  useWatchlistSentiment,
} from '@/api/queries'
import type { Watchlist, WatchedSentiment } from '@/api/types'
import { ArticleCard } from '@/components/ArticleCard'
import { TargetPicker } from '@/components/TargetPicker'
import { EstimateTag, Pill } from '@/components/badges'
import { TimelineSummary } from '@/components/TimelineSummary'
import { useToast } from '@/components/toast-context'
import { Async, Card, EmptyState, Notice, PageHeader, Pagination, Segmented, Tabs } from '@/components/ui'
import { TRIGGERS } from '@/lib/constants'
import { fmtSigned, scoreClass } from '@/lib/format'
import { useUrlParams } from '@/hooks/useUrlParams'

type Tab = 'news' | 'sentiment' | 'alerts'

function Items({ watchlist }: { watchlist: Watchlist }) {
  const add = useAddWatchlistItem(watchlist.id)
  const remove = useRemoveWatchlistItem(watchlist.id)
  const toast = useToast()
  const [targets, setTargets] = useState<{ tickers: string[]; sectors: string[] }>({ tickers: [], sectors: [] })

  const addAll = async () => {
    try {
      for (const ticker of targets.tickers) await add.mutateAsync({ ticker })
      for (const sector of targets.sectors) await add.mutateAsync({ sector })
      setTargets({ tickers: [], sectors: [] })
    } catch (error) {
      toast({ kind: 'error', title: 'Could not add everything', body: errorMessage(error) })
    }
  }

  return (
    <Card title={`Items (${watchlist.items.length})`}>
      {watchlist.items.length === 0 ? (
        <p className="mb-4 text-sm text-slate-500">Nothing here yet. Add stocks or sectors below.</p>
      ) : (
        <ul className="mb-4 divide-y divide-slate-100">
          {watchlist.items.map((i) => (
            <li key={i.id} className="flex items-center justify-between gap-3 py-2 text-sm">
              <span className="min-w-0">
                {i.kind === 'stock' && i.ticker ? (
                  <Link to={`/stocks/${i.ticker}`} className="font-semibold text-brand-700 hover:underline">
                    {i.ticker}
                  </Link>
                ) : (
                  <Link to={`/sectors/${i.sector}`} className="font-semibold text-slate-800 hover:underline">
                    {i.name}
                  </Link>
                )}
                <span className="ml-2 truncate text-slate-500">{i.kind === 'stock' ? i.name : 'sector'}</span>
              </span>
              <button
                className="btn-ghost text-red-600 hover:bg-red-50"
                disabled={remove.isPending}
                aria-label={`Remove ${i.ticker ?? i.name}`}
                onClick={() => remove.mutate(i.id, { onError: (e) => toast({ kind: 'error', title: 'Could not remove it', body: errorMessage(e) }) })}
              >
                Remove
              </button>
            </li>
          ))}
        </ul>
      )}
      <div className="border-t border-slate-100 pt-4">
        <TargetPicker tickers={targets.tickers} sectors={targets.sectors} onChange={setTargets} />
        <button
          className="btn-secondary mt-3"
          disabled={add.isPending || (targets.tickers.length === 0 && targets.sectors.length === 0)}
          onClick={() => void addAll()}
        >
          {add.isPending ? 'Adding…' : 'Add to watchlist'}
        </button>
      </div>
    </Card>
  )
}

function NewsTab({ id }: { id: number }) {
  const [page, setPage] = useState(1)
  const query = useWatchlistNews(id, page)
  return (
    <Async query={query}>
      {(data) =>
        data.items.length === 0 ? (
          <EmptyState title="No news for this watchlist yet" hint="News appears here once it mentions a watched stock or is tagged with a watched sector." />
        ) : (
          <div className={query.isPlaceholderData ? 'opacity-60' : ''}>
            <div className="space-y-2.5">
              {data.items.map((a) => (
                <ArticleCard key={a.id} article={a} />
              ))}
            </div>
            <Pagination page={data.page} pages={data.pages} total={data.total} noun="article" onPage={setPage} />
          </div>
        )
      }
    </Async>
  )
}

function SentimentRow({ item, hours, baselineDays }: { item: WatchedSentiment; hours: number; baselineDays: number }) {
  const [open, setOpen] = useState(false)
  return (
    <li className="py-3 first:pt-0 last:pb-0">
      <div className="flex flex-wrap items-center gap-x-4 gap-y-1">
        <span className="min-w-24 font-semibold text-slate-900">{item.subject}</span>
        <span className="text-xs text-slate-400">{item.kind}</span>
        <span className="text-sm">
          last {hours}h: <b className={scoreClass(item.recent_avg_score)}>{fmtSigned(item.recent_avg_score, 0)}</b>{' '}
          <span className="text-xs text-slate-400">({item.recent_articles})</span>
        </span>
        <span className="text-sm">
          previous {baselineDays}d: <b className={scoreClass(item.baseline_avg_score)}>{fmtSigned(item.baseline_avg_score, 0)}</b>{' '}
          <span className="text-xs text-slate-400">({item.baseline_articles})</span>
        </span>
        {item.change === null || item.change === undefined ? (
          <span className="text-xs text-slate-400">not enough articles to compare</span>
        ) : (
          <Pill className={item.flagged ? 'bg-amber-100 text-amber-900 ring-amber-300' : 'bg-slate-100 text-slate-600 ring-slate-200'}>
            change {fmtSigned(item.change, 0)} {item.flagged && '· notable'}
          </Pill>
        )}
        <button className="btn-ghost ml-auto px-2 py-0.5 text-xs" onClick={() => setOpen((v) => !v)} aria-expanded={open}>
          {open ? 'Hide history' : 'Show history'}
        </button>
      </div>
      {open && (
        <div className="mt-3">
          <TimelineSummary timeline={item.timeline} height={170} />
        </div>
      )}
    </li>
  )
}

function SentimentTab({ id }: { id: number }) {
  const [days, setDays] = useState(30)
  const query = useWatchlistSentiment(id, days)
  return (
    <Card
      title={
        <span className="flex items-center gap-2">
          Sentiment history and changes <EstimateTag>Model reading</EstimateTag>
        </span>
      }
      subtitle="Tone of news coverage per item. A change is only reported when both the recent window and the baseline have enough articles."
      actions={
        <Segmented
          label="History"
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
      <Async query={query}>
        {(data) =>
          data.items.length === 0 ? (
            <EmptyState title="Nothing to show" hint="Add stocks or sectors to this watchlist first." />
          ) : (
            <>
              <ul className="divide-y divide-slate-100">
                {data.items.map((i) => (
                  <SentimentRow key={`${i.kind}-${i.subject}`} item={i} hours={data.recent_window_hours} baselineDays={data.baseline_days} />
                ))}
              </ul>
              <p className="mt-3 text-xs text-slate-500">{data.note} “Notable” means a move of at least {data.threshold} points.</p>
            </>
          )
        }
      </Async>
    </Card>
  )
}

function AlertsTab({ id }: { id: number }) {
  const alerts = useAlerts()
  return (
    <Card
      title="Alert rules for this watchlist"
      actions={
        <Link className="btn-primary" to={`/alerts?tab=rules&new=1&watchlist=${id}`}>
          New alert
        </Link>
      }
    >
      <Async query={alerts}>
        {(all) => {
          const mine = all.filter((a) => a.watchlist_id === id)
          return mine.length === 0 ? (
            <p className="text-sm text-slate-500">No alerts yet. Create one to be notified about news or sentiment changes for this list.</p>
          ) : (
            <ul className="divide-y divide-slate-100">
              {mine.map((a) => (
                <li key={a.id} className="flex flex-wrap items-center gap-2 py-2 text-sm">
                  <span className="font-medium">{a.name}</span>
                  <Pill className="bg-slate-100 text-slate-700 ring-slate-200">{TRIGGERS[a.trigger_type].label}</Pill>
                  <span className="text-xs text-slate-500">{a.channels.join(', ')}</span>
                  {!a.is_active && <Pill className="bg-amber-50 text-amber-800 ring-amber-200">paused</Pill>}
                </li>
              ))}
            </ul>
          )
        }}
      </Async>
    </Card>
  )
}

export default function WatchlistDetail() {
  const { id: rawId } = useParams()
  const id = Number(rawId)
  const navigate = useNavigate()
  const toast = useToast()
  const url = useUrlParams()
  const tab = (url.get('tab', 'news') as Tab) || 'news'
  const query = useWatchlist(id)
  const update = useUpdateWatchlist(id)
  const del = useDeleteWatchlist()
  const [editing, setEditing] = useState(false)
  const [name, setName] = useState('')

  return (
    <Async query={query}>
      {(w) => (
        <>
          <Link to="/watchlists" className="btn-ghost mb-2 -ml-2">
            ← All watchlists
          </Link>
          <PageHeader
            title={
              editing ? (
                <form
                  className="flex items-center gap-2"
                  onSubmit={(e) => {
                    e.preventDefault()
                    update.mutate(
                      { name },
                      {
                        onSuccess: () => setEditing(false),
                        onError: (err) => toast({ kind: 'error', title: 'Could not rename', body: errorMessage(err) }),
                      },
                    )
                  }}
                >
                  <input className="input max-w-xs text-base" value={name} maxLength={120} autoFocus onChange={(e) => setName(e.target.value)} aria-label="Watchlist name" />
                  <button className="btn-primary" type="submit" disabled={!name.trim() || update.isPending}>
                    Save
                  </button>
                  <button className="btn-ghost" type="button" onClick={() => setEditing(false)}>
                    Cancel
                  </button>
                </form>
              ) : (
                w.name
              )
            }
            subtitle={w.description ?? undefined}
            actions={
              <>
                {!editing && (
                  <button
                    className="btn-secondary"
                    onClick={() => {
                      setName(w.name)
                      setEditing(true)
                    }}
                  >
                    Rename
                  </button>
                )}
                <button
                  className="btn-danger"
                  disabled={del.isPending}
                  onClick={() => {
                    if (!window.confirm(`Delete “${w.name}” and the alert rules tied to it?`)) return
                    del.mutate(w.id, {
                      onSuccess: () => navigate('/watchlists'),
                      onError: (err) => toast({ kind: 'error', title: 'Could not delete', body: errorMessage(err) }),
                    })
                  }}
                >
                  Delete
                </button>
              </>
            }
          />
          <div className="grid gap-5 lg:grid-cols-3">
            <div className="lg:col-span-1">
              <Items watchlist={w} />
            </div>
            <div className="min-w-0 lg:col-span-2">
              {w.items.length === 0 && <div className="mb-4"><Notice tone="info">This watchlist is empty, so there is no news or sentiment to show.</Notice></div>}
              <Tabs
                value={tab}
                onChange={(t) => url.set({ tab: t === 'news' ? '' : t })}
                tabs={[
                  { value: 'news', label: 'News' },
                  { value: 'sentiment', label: 'Sentiment' },
                  { value: 'alerts', label: 'Alerts' },
                ]}
              />
              {tab === 'news' && <NewsTab id={w.id} />}
              {tab === 'sentiment' && <SentimentTab id={w.id} />}
              {tab === 'alerts' && <AlertsTab id={w.id} />}
            </div>
          </div>
        </>
      )}
    </Async>
  )
}
