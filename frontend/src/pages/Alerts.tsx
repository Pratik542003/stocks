import { useEffect, useState } from 'react'
import { Link } from 'react-router-dom'

import { errorMessage } from '@/api/client'
import {
  useAlertEvents,
  useAlerts,
  useCreateAlert,
  useDeleteAlert,
  useMarkRead,
  useTestNotification,
  useUpdateAlert,
  useWatchlists,
} from '@/api/queries'
import type { Alert, AlertChannel, AlertEvent, AlertTrigger, ImpactLevel } from '@/api/types'
import { useAuth } from '@/auth/context'
import { EstimateTag, ImpactBadge, Pill } from '@/components/badges'
import { useToast } from '@/components/toast-context'
import { Async, Card, EmptyState, Field, Notice, PageHeader, Pagination, Tabs } from '@/components/ui'
import { useUrlParams } from '@/hooks/useUrlParams'
import { CHANNELS, IMPACT_LEVELS, TRIGGERS } from '@/lib/constants'
import { formatDateTime, timeAgo } from '@/lib/format'

type Tab = 'rules' | 'notifications'
const TRIGGER_KEYS = Object.keys(TRIGGERS) as AlertTrigger[]
const CHANNEL_KEYS = Object.keys(CHANNELS) as AlertChannel[]

interface FormState {
  name: string
  trigger: AlertTrigger
  watchlistId: string
  channels: AlertChannel[]
  minImpact: ImpactLevel | ''
  minSentiment: string
  changeThreshold: string
  cooldown: string
  notes: string
}

const blank = (watchlistId = ''): FormState => ({
  name: '',
  trigger: watchlistId ? 'watchlist_news' : 'high_impact_news',
  watchlistId,
  channels: ['websocket'],
  minImpact: '',
  minSentiment: '',
  changeThreshold: '',
  cooldown: '0',
  notes: '',
})

const fromAlert = (a: Alert): FormState => ({
  name: a.name,
  trigger: a.trigger_type,
  watchlistId: a.watchlist_id ? String(a.watchlist_id) : '',
  channels: a.channels,
  minImpact: a.min_impact_level ?? '',
  minSentiment: a.min_abs_sentiment_score === null ? '' : String(a.min_abs_sentiment_score),
  changeThreshold: a.sentiment_change_threshold === null ? '' : String(a.sentiment_change_threshold),
  cooldown: String(a.cooldown_minutes),
  notes: a.notes ?? '',
})

function AlertForm({ editing, initial, onDone }: { editing: Alert | null; initial: FormState; onDone: () => void }) {
  const { user } = useAuth()
  const watchlists = useWatchlists()
  const create = useCreateAlert()
  const update = useUpdateAlert()
  const toast = useToast()
  const [f, setF] = useState<FormState>(initial)
  const set = <K extends keyof FormState>(key: K, value: FormState[K]) => setF((cur) => ({ ...cur, [key]: value }))

  const meta = TRIGGERS[f.trigger]
  const isSentiment = f.trigger === 'sentiment_change'
  const busy = create.isPending || update.isPending
  const telegramReady = !!user?.telegram_chat_id

  const toggleChannel = (c: AlertChannel) =>
    set('channels', f.channels.includes(c) ? f.channels.filter((x) => x !== c) : [...f.channels, c])

  const submit = async () => {
    const minSentiment = f.minSentiment === '' ? null : Number(f.minSentiment)
    const threshold = f.changeThreshold === '' ? null : Number(f.changeThreshold)
    try {
      if (editing) {
        await update.mutateAsync({
          id: editing.id,
          body: {
            name: f.name,
            channels: f.channels,
            min_impact_level: isSentiment ? null : f.minImpact || null,
            min_abs_sentiment_score: isSentiment ? null : minSentiment,
            sentiment_change_threshold: isSentiment ? threshold : null,
            cooldown_minutes: Number(f.cooldown) || 0,
            notes: f.notes || null,
          },
        })
      } else {
        await create.mutateAsync({
          name: f.name,
          trigger_type: f.trigger,
          channels: f.channels,
          watchlist_id: f.watchlistId ? Number(f.watchlistId) : null,
          min_impact_level: isSentiment ? null : f.minImpact || null,
          min_abs_sentiment_score: isSentiment ? null : minSentiment,
          sentiment_change_threshold: isSentiment ? threshold : null,
          cooldown_minutes: Number(f.cooldown) || 0,
          notes: f.notes || null,
        })
      }
      toast({ kind: 'success', title: editing ? 'Alert updated' : 'Alert created', body: editing ? undefined : 'Only news published from now on can trigger it.' })
      onDone()
    } catch (error) {
      toast({ kind: 'error', title: 'Could not save the alert', body: errorMessage(error) })
    }
  }

  return (
    <Card title={editing ? `Edit “${editing.name}”` : 'New alert rule'} subtitle="A rule says when to notify you and where. Impact levels are model estimates.">
      <form
        className="space-y-4"
        onSubmit={(e) => {
          e.preventDefault()
          void submit()
        }}
      >
        <div className="grid gap-3 sm:grid-cols-2">
          <Field label="Name">
            <input className="input" required maxLength={120} value={f.name} onChange={(e) => set('name', e.target.value)} placeholder="e.g. Big moves on my banks" />
          </Field>
          <Field label="Trigger" hint={meta.help}>
            <select className="input" value={f.trigger} disabled={!!editing} onChange={(e) => set('trigger', e.target.value as AlertTrigger)}>
              {TRIGGER_KEYS.map((k) => (
                <option key={k} value={k}>
                  {TRIGGERS[k].label}
                </option>
              ))}
            </select>
          </Field>
          <Field label={meta.needsWatchlist ? 'Watchlist (required)' : 'Limit to a watchlist (optional)'}>
            <select className="input" value={f.watchlistId} disabled={!!editing} required={meta.needsWatchlist} onChange={(e) => set('watchlistId', e.target.value)}>
              <option value="">{meta.needsWatchlist ? 'Choose a watchlist…' : 'All tracked stocks and sectors'}</option>
              {watchlists.data?.map((w) => (
                <option key={w.id} value={w.id}>
                  {w.name} ({w.items.length})
                </option>
              ))}
            </select>
          </Field>
          <Field label="Quiet period (minutes)" hint="Minimum time between notifications from this rule. 0 = no limit.">
            <input className="input" type="number" min={0} max={10080} value={f.cooldown} onChange={(e) => set('cooldown', e.target.value)} />
          </Field>
          {!isSentiment && (
            <>
              <Field label="Minimum estimated impact" hint="Leave on default for the trigger’s own level (High for high-impact, Moderate for global events).">
                <select className="input" value={f.minImpact} onChange={(e) => set('minImpact', e.target.value as ImpactLevel | '')}>
                  <option value="">Default for this trigger</option>
                  {IMPACT_LEVELS.slice(0, 4).map((l) => (
                    <option key={l}>{l}</option>
                  ))}
                </select>
              </Field>
              <Field label="Minimum |sentiment score| (optional)" hint="0–100. Only news at least this strongly worded positive or negative.">
                <input className="input" type="number" min={0} max={100} value={f.minSentiment} onChange={(e) => set('minSentiment', e.target.value)} />
              </Field>
            </>
          )}
          {isSentiment && (
            <Field label="Change threshold (points)" hint="Move on the −100…+100 scale versus the recent baseline. Default 25.">
              <input className="input" type="number" min={1} max={200} value={f.changeThreshold} onChange={(e) => set('changeThreshold', e.target.value)} placeholder="25" />
            </Field>
          )}
        </div>

        <fieldset>
          <legend className="label">Notify me via</legend>
          <div className="space-y-1.5">
            {CHANNEL_KEYS.map((c) => {
              const blocked = c === 'telegram' && !telegramReady
              return (
                <label key={c} className={`flex items-start gap-2 text-sm ${blocked ? 'opacity-60' : ''}`}>
                  <input type="checkbox" className="mt-1" disabled={blocked} checked={f.channels.includes(c)} onChange={() => toggleChannel(c)} />
                  <span>
                    <span className="font-medium text-slate-800">{CHANNELS[c].label}</span>
                    <span className="block text-xs text-slate-500">
                      {CHANNELS[c].help}
                      {blocked && (
                        <>
                          {' '}
                          <Link to="/settings" className="font-medium text-brand-700 underline">
                            Add your chat id
                          </Link>
                          .
                        </>
                      )}
                    </span>
                  </span>
                </label>
              )
            })}
          </div>
        </fieldset>

        <Field label="Notes (optional)">
          <input className="input" maxLength={1000} value={f.notes} onChange={(e) => set('notes', e.target.value)} />
        </Field>

        <div className="flex gap-2">
          <button className="btn-primary" type="submit" disabled={busy || !f.name.trim() || f.channels.length === 0 || (meta.needsWatchlist && !f.watchlistId)}>
            {busy ? 'Saving…' : editing ? 'Save changes' : 'Create alert'}
          </button>
          <button className="btn-ghost" type="button" onClick={onDone}>
            Cancel
          </button>
        </div>
      </form>
    </Card>
  )
}

function RuleCard({ alert, watchlistName, onEdit }: { alert: Alert; watchlistName?: string; onEdit: () => void }) {
  const update = useUpdateAlert()
  const del = useDeleteAlert()
  const toast = useToast()
  const details = [
    watchlistName ? `watchlist: ${watchlistName}` : alert.watchlist_id ? 'watchlist' : 'all tracked stocks',
    alert.min_impact_level ? `impact ≥ ${alert.min_impact_level}` : null,
    alert.min_abs_sentiment_score !== null ? `|sentiment| ≥ ${alert.min_abs_sentiment_score}` : null,
    alert.sentiment_change_threshold !== null ? `change ≥ ${alert.sentiment_change_threshold} pts` : null,
    alert.cooldown_minutes > 0 ? `quiet ${alert.cooldown_minutes} min` : null,
  ].filter(Boolean)

  return (
    <li className="card card-pad">
      <div className="flex flex-wrap items-start justify-between gap-2">
        <div className="min-w-0">
          <h3 className="flex flex-wrap items-center gap-2 font-semibold text-slate-900">
            {alert.name}
            <Pill className="bg-slate-100 text-slate-700 ring-slate-200">{TRIGGERS[alert.trigger_type].label}</Pill>
            {!alert.is_active && <Pill className="bg-amber-50 text-amber-800 ring-amber-200">paused</Pill>}
          </h3>
          <p className="mt-1 text-xs text-slate-500">{details.join(' · ')}</p>
          <p className="mt-0.5 text-xs text-slate-500">
            via {alert.channels.map((c) => CHANNELS[c].label).join(', ')} · {alert.last_triggered_at ? `last fired ${timeAgo(alert.last_triggered_at)}` : 'not fired yet'}
          </p>
          {alert.notes && <p className="mt-1 text-xs text-slate-400">{alert.notes}</p>}
        </div>
        <div className="flex gap-1.5">
          <button
            className="btn-secondary"
            disabled={update.isPending}
            onClick={() =>
              update.mutate({ id: alert.id, body: { is_active: !alert.is_active } }, { onError: (e) => toast({ kind: 'error', title: 'Could not update', body: errorMessage(e) }) })
            }
          >
            {alert.is_active ? 'Pause' : 'Resume'}
          </button>
          <button className="btn-secondary" onClick={onEdit}>
            Edit
          </button>
          <button
            className="btn-danger"
            disabled={del.isPending}
            onClick={() => {
              if (window.confirm(`Delete “${alert.name}” and its notification history?`)) {
                del.mutate(alert.id, { onError: (e) => toast({ kind: 'error', title: 'Could not delete', body: errorMessage(e) }) })
              }
            }}
          >
            Delete
          </button>
        </div>
      </div>
    </li>
  )
}

function RulesTab() {
  const url = useUrlParams()
  const alerts = useAlerts()
  const watchlists = useWatchlists()
  const [editing, setEditing] = useState<Alert | null>(null)
  const [creating, setCreating] = useState(url.get('new') === '1')
  const prefill = url.get('watchlist')
  const names = new Map((watchlists.data ?? []).map((w) => [w.id, w.name]))

  const close = () => {
    setEditing(null)
    setCreating(false)
    if (url.get('new')) url.set({ new: '', watchlist: '' })
  }

  return (
    <div className="space-y-4">
      {editing ? (
        <AlertForm editing={editing} initial={fromAlert(editing)} onDone={close} />
      ) : creating ? (
        <AlertForm editing={null} initial={blank(prefill)} onDone={close} />
      ) : (
        <div>
          <button className="btn-primary" onClick={() => setCreating(true)}>
            + New alert rule
          </button>
        </div>
      )}
      <Async query={alerts}>
        {(all) =>
          all.length === 0 ? (
            <EmptyState title="No alert rules yet" hint="Create one to be notified about high-impact news, regulatory announcements, earnings or sentiment changes." />
          ) : (
            <ul className="space-y-3">
              {all.map((a) => (
                <RuleCard key={a.id} alert={a} watchlistName={a.watchlist_id ? names.get(a.watchlist_id) : undefined} onEdit={() => setEditing(a)} />
              ))}
            </ul>
          )
        }
      </Async>
    </div>
  )
}

const DELIVERY_STYLE = {
  sent: 'bg-emerald-50 text-emerald-800 ring-emerald-200',
  failed: 'bg-red-50 text-red-800 ring-red-200',
  skipped: 'bg-slate-100 text-slate-600 ring-slate-200',
} as const

function EventCard({ event }: { event: AlertEvent }) {
  const mark = useMarkRead()
  const unread = event.read_at === null
  return (
    <li className={`card card-pad ${unread ? 'border-l-4 border-l-brand-500' : ''}`}>
      <div className="flex flex-wrap items-center gap-2 text-xs text-slate-500">
        <Pill className="bg-slate-100 text-slate-700 ring-slate-200">{TRIGGERS[event.trigger_type].label}</Pill>
        {event.severity && <ImpactBadge level={event.severity} />}
        <EstimateTag />
        <span title={formatDateTime(event.created_at)}>{timeAgo(event.created_at)}</span>
        <span className="text-slate-400">rule: {event.alert_name}</span>
        {event.suppressed && <Pill className="bg-amber-50 text-amber-800 ring-amber-200" title="The rule fired more often than allowed in one run, so this was recorded but not sent">not sent (flood limit)</Pill>}
      </div>
      <h3 className="mt-1.5 text-[15px] font-semibold text-slate-900">{event.title}</h3>
      <p className="mt-1 whitespace-pre-line text-sm text-slate-600">{event.message}</p>
      <div className="mt-2 flex flex-wrap items-center gap-2">
        {event.deliveries.map((d) => (
          <Pill key={d.channel} className={DELIVERY_STYLE[d.status]} title={d.detail ?? undefined}>
            {d.channel}: {d.status}
          </Pill>
        ))}
        <span className="ml-auto flex gap-2">
          {event.article_id && (
            <Link to={`/news/${event.article_id}`} className="btn-secondary">
              Open article
            </Link>
          )}
          {unread && (
            <button className="btn-ghost" disabled={mark.isPending} onClick={() => mark.mutate(event.id)}>
              Mark read
            </button>
          )}
        </span>
      </div>
    </li>
  )
}

function TestCard() {
  const test = useTestNotification()
  const toast = useToast()
  const { user } = useAuth()
  const [channels, setChannels] = useState<AlertChannel[]>(['websocket'])
  return (
    <Card title="Send a test notification" subtitle="Check that a channel works before relying on it.">
      <div className="flex flex-wrap items-center gap-4">
        {CHANNEL_KEYS.map((c) => (
          <label key={c} className="flex items-center gap-1.5 text-sm">
            <input type="checkbox" checked={channels.includes(c)} onChange={() => setChannels((cur) => (cur.includes(c) ? cur.filter((x) => x !== c) : [...cur, c]))} />
            {CHANNELS[c].label}
          </label>
        ))}
        <button
          className="btn-secondary"
          disabled={test.isPending || channels.length === 0}
          onClick={() => test.mutate(channels, { onError: (e) => toast({ kind: 'error', title: 'Test failed', body: errorMessage(e) }) })}
        >
          {test.isPending ? 'Sending…' : 'Send test'}
        </button>
      </div>
      {channels.includes('telegram') && !user?.telegram_chat_id && (
        <p className="mt-2 text-xs text-amber-700">
          You have not saved a Telegram chat id yet (<Link to="/settings" className="underline">Settings</Link>).
        </p>
      )}
      {test.data && (
        <ul className="mt-3 space-y-1 text-sm">
          {test.data.results.map((r) => (
            <li key={r.channel} className="flex flex-wrap items-center gap-2">
              <Pill className={DELIVERY_STYLE[r.status]}>
                {r.channel}: {r.status}
              </Pill>
              {r.detail && <span className="text-xs text-slate-500">{r.detail}</span>}
            </li>
          ))}
        </ul>
      )}
    </Card>
  )
}

function NotificationsTab() {
  const url = useUrlParams()
  const page = url.getInt('page', 1)
  const unreadOnly = url.get('unread') === '1'
  const trigger = url.get('trigger') as AlertTrigger | ''
  const events = useAlertEvents(page, unreadOnly, trigger)
  const markAll = useMarkRead()

  // Opening the list from the bell should show the newest first and stay fresh as alerts arrive.
  useEffect(() => {
    void events.refetch()
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [])

  return (
    <div className="space-y-4">
      <TestCard />
      <div className="flex flex-wrap items-end gap-3">
        <label>
          <span className="label">Trigger</span>
          <select className="input" value={trigger} onChange={(e) => url.set({ trigger: e.target.value })}>
            <option value="">All triggers</option>
            {TRIGGER_KEYS.map((k) => (
              <option key={k} value={k}>
                {TRIGGERS[k].label}
              </option>
            ))}
          </select>
        </label>
        <label className="mb-1.5 flex items-center gap-2 text-sm">
          <input type="checkbox" checked={unreadOnly} onChange={(e) => url.set({ unread: e.target.checked ? '1' : '' })} />
          Unread only
        </label>
        <button className="btn-secondary ml-auto" disabled={markAll.isPending} onClick={() => markAll.mutate('all')}>
          Mark all read
        </button>
      </div>
      <Async query={events}>
        {(data) =>
          data.items.length === 0 ? (
            <EmptyState title={unreadOnly ? 'No unread notifications' : 'No notifications yet'} hint="When a rule fires, the notification and how it was delivered show up here." />
          ) : (
            <div className={events.isPlaceholderData ? 'opacity-60' : ''}>
              <ul className="space-y-3">
                {data.items.map((e) => (
                  <EventCard key={e.id} event={e} />
                ))}
              </ul>
              <Pagination page={data.page} pages={data.pages} total={data.total} noun="notification" onPage={(p) => url.set({ page: p })} />
            </div>
          )
        }
      </Async>
    </div>
  )
}

export default function Alerts() {
  const url = useUrlParams()
  const tab = (url.get('tab', 'rules') as Tab) || 'rules'
  return (
    <>
      <PageHeader title="Alerts" subtitle="Rules that notify you about news and sentiment, and the history of what they sent." />
      <div className="mb-4">
        <Notice tone="info">
          Alerts are based on model estimates and can be wrong or late. Only news published after a rule is created can trigger it, and the same news never notifies a rule twice.
        </Notice>
      </div>
      <Tabs
        value={tab}
        onChange={(t) => url.set({ tab: t === 'rules' ? '' : t })}
        tabs={[
          { value: 'rules', label: 'Rules' },
          { value: 'notifications', label: 'Notifications' },
        ]}
      />
      {tab === 'rules' ? <RulesTab /> : <NotificationsTab />}
    </>
  )
}
