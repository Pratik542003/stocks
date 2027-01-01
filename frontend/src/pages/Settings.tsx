import { useQuery } from '@tanstack/react-query'
import { useState } from 'react'

import { api, errorMessage } from '@/api/client'
import { useAdminActions, useHealth, useNewsSources, useUpdateProfile } from '@/api/queries'
import type { HealthResponse } from '@/api/types'
import { useAuth } from '@/auth/context'
import { Pill } from '@/components/badges'
import { useToast } from '@/components/toast-context'
import { Card, Field, Notice, PageHeader, Spinner } from '@/components/ui'
import { formatDateTime, timeAgo } from '@/lib/format'
import { useLive } from '@/realtime/context'

interface ModelStatus {
  configured_backend: string
  active_backend: string
  ml_packages_installed: boolean
  model_loaded: boolean
  model_name: string | null
  license_note: string | null
}

function ProfileCard() {
  const { user } = useAuth()
  const update = useUpdateProfile()
  const toast = useToast()
  const [name, setName] = useState(user?.full_name ?? '')
  const [chat, setChat] = useState(user?.telegram_chat_id ?? '')
  if (!user) return null

  return (
    <Card title="Profile" subtitle={user.email}>
      <form
        className="space-y-4"
        onSubmit={(e) => {
          e.preventDefault()
          update.mutate(
            { full_name: name.trim() || null, telegram_chat_id: chat.trim() || null },
            {
              onSuccess: () => toast({ kind: 'success', title: 'Profile saved' }),
              onError: (error) => toast({ kind: 'error', title: 'Could not save', body: errorMessage(error) }),
            },
          )
        }}
      >
        <Field label="Name">
          <input className="input" maxLength={200} value={name} onChange={(e) => setName(e.target.value)} />
        </Field>
        <Field
          label="Telegram chat id"
          hint="Message your bot, then open https://api.telegram.org/bot<TOKEN>/getUpdates to find your numeric chat id (or use @channelname). Needed for Telegram alerts; verify it on the Alerts page."
        >
          <input className="input" value={chat} placeholder="e.g. 123456789" onChange={(e) => setChat(e.target.value)} pattern="^-?\d{1,20}$|^@[A-Za-z0-9_]{5,32}$" title="A numeric chat id or @channelname" />
        </Field>
        <button className="btn-primary" type="submit" disabled={update.isPending}>
          {update.isPending ? 'Saving…' : 'Save profile'}
        </button>
      </form>
    </Card>
  )
}

function SystemCard() {
  const health = useHealth()
  const live = useLive()
  const model = useQuery({ queryKey: ['sentiment-model'], queryFn: async () => (await api.get<ModelStatus>('/sentiment/model')).data, retry: false })
  const sources = useNewsSources()

  const tone = (status: string) => (status === 'ok' ? 'bg-emerald-50 text-emerald-800 ring-emerald-200' : status === 'degraded' ? 'bg-amber-50 text-amber-800 ring-amber-200' : 'bg-red-50 text-red-800 ring-red-200')
  const components = Object.entries((health.data as HealthResponse | undefined)?.components ?? {}) as [string, { status?: string; detail?: string } | string][]

  return (
    <Card title="System status" subtitle="What the backend is running right now">
      <dl className="space-y-3 text-sm">
        <div className="flex flex-wrap items-center gap-2">
          <dt className="w-32 text-slate-500">API</dt>
          <dd>
            {health.isPending ? <Spinner label="" className="py-0" /> : health.isError ? <Pill className={tone('unhealthy')}>unreachable</Pill> : <Pill className={tone(health.data.status)}>{health.data.status}</Pill>}
            {health.data && <span className="ml-2 text-xs text-slate-500">v{health.data.version} · {health.data.environment}</span>}
          </dd>
        </div>
        {components.map(([name, value]) => {
          const status = typeof value === 'string' ? value : (value.status ?? 'unknown')
          const detail = typeof value === 'string' ? null : (value.detail ?? null)
          return (
            <div key={name} className="flex flex-wrap items-center gap-2">
              <dt className="w-32 text-slate-500">{name}</dt>
              <dd>
                <Pill className={tone(status)}>{status}</Pill>
                {detail && <span className="ml-2 text-xs text-slate-500">{detail}</span>}
              </dd>
            </div>
          )
        })}
        <div className="flex flex-wrap items-center gap-2">
          <dt className="w-32 text-slate-500">Live updates</dt>
          <dd>
            <Pill className={live.status === 'open' ? tone('ok') : tone('degraded')}>{live.status}</Pill>
          </dd>
        </div>
        <div className="flex flex-wrap items-start gap-2">
          <dt className="w-32 text-slate-500">Sentiment model</dt>
          <dd className="min-w-0">
            {model.data ? (
              <>
                <Pill className={model.data.active_backend === 'finbert' ? tone('ok') : tone('degraded')}>{model.data.active_backend}</Pill>
                <span className="ml-2 text-xs text-slate-500">
                  {model.data.model_loaded ? `${model.data.model_name} loaded` : 'not loaded yet'}
                  {model.data.active_backend !== 'finbert' && ' · using the simple word-list baseline, not FinBERT'}
                </span>
                {model.data.license_note && <p className="mt-1 text-xs text-slate-400">{model.data.license_note}</p>}
              </>
            ) : (
              <span className="text-xs text-slate-400">{model.isError ? 'unavailable' : '…'}</span>
            )}
          </dd>
        </div>
      </dl>
      {sources.data && (
        <div className="mt-5 border-t border-slate-100 pt-4">
          <h3 className="mb-2 text-xs font-semibold uppercase tracking-wide text-slate-500">News sources</h3>
          <ul className="divide-y divide-slate-100 text-sm">
            {sources.data.map((s) => (
              <li key={s.slug} className="flex flex-wrap items-center gap-x-3 gap-y-0.5 py-1.5">
                <span className="w-36 font-medium text-slate-800">{s.name}</span>
                <Pill className={s.last_status === 'success' ? tone('ok') : s.last_status ? tone('degraded') : 'bg-slate-100 text-slate-500 ring-slate-200'}>{s.last_status ?? (s.is_active ? 'not fetched yet' : 'inactive')}</Pill>
                <span className="text-xs text-slate-400">{s.last_success_at ? `last success ${timeAgo(s.last_success_at)} (${formatDateTime(s.last_success_at)})` : ''}</span>
                {s.last_error && <span className="w-full text-xs text-red-600">{s.last_error}</span>}
              </li>
            ))}
          </ul>
        </div>
      )}
    </Card>
  )
}

function AdminCard() {
  const actions = useAdminActions()
  const toast = useToast()
  const [log, setLog] = useState<string[]>([])

  const run = async (label: string, job: () => Promise<unknown>) => {
    setLog((l) => [`${label}: running…`, ...l])
    try {
      const result = await job()
      setLog((l) => [`${label}: done. ${summarise(result)}`, ...l.slice(1)])
    } catch (error) {
      const message = errorMessage(error)
      setLog((l) => [`${label}: failed. ${message}`, ...l.slice(1)])
      toast({ kind: 'error', title: `${label} failed`, body: message })
    }
  }

  const pipeline = async () => {
    await run('Detect companies', () => actions.runEntities.mutateAsync())
    await run('Analyse sentiment', () => actions.runSentiment.mutateAsync())
    await run('Assess impact', () => actions.runImpact.mutateAsync())
  }

  const busy = Object.values(actions).some((m) => m.isPending)
  return (
    <Card title="Administrator tools" subtitle="These call endpoints that need a superuser account; anyone else gets a 403 message.">
      <div className="flex flex-wrap gap-2">
        <button className="btn-secondary" disabled={busy} onClick={() => void run('Ingest news', () => actions.ingest.mutateAsync(undefined))}>
          Fetch news now
        </button>
        <button className="btn-secondary" disabled={busy} onClick={() => void pipeline()}>
          Analyse pending news
        </button>
        <button className="btn-secondary" disabled={busy} onClick={() => void run('Refresh prices', () => actions.refreshPrices.mutateAsync({ scopes: ['stocks', 'indices', 'sectors'], interval: '1d' }))}>
          Refresh daily prices
        </button>
        <button className="btn-secondary" disabled={busy} onClick={() => void run('Evaluate alerts', () => actions.evaluateAlerts.mutateAsync())}>
          Evaluate alert rules
        </button>
      </div>
      <p className="mt-2 text-xs text-slate-500">
        Fetching news and prices can take a minute. The first analysis run downloads the FinBERT and embedding models if they are not cached.
      </p>
      {log.length > 0 && (
        <ul className="mt-3 space-y-1 rounded-lg bg-slate-50 p-3 font-mono text-xs text-slate-700">
          {log.map((line, i) => (
            <li key={`${i}-${line}`}>{line}</li>
          ))}
        </ul>
      )}
    </Card>
  )
}

function summarise(result: unknown): string {
  if (Array.isArray(result)) {
    return result.map((r: { source?: string; status?: string; inserted?: number }) => `${r.source}: ${r.status}${r.inserted !== undefined ? ` (+${r.inserted})` : ''}`).join('; ')
  }
  if (result && typeof result === 'object') {
    const r = result as Record<string, unknown>
    const keys = ['ok', 'no_data', 'failed', 'bars_changed', 'analyzed', 'remaining', 'assessments', 'impact_analyzed', 'events_created', 'rules']
    return keys.filter((k) => k in r).map((k) => `${k.replace('_', ' ')} ${String(r[k])}`).join(', ')
  }
  return ''
}

export default function Settings() {
  return (
    <>
      <PageHeader title="Settings" subtitle="Your profile, the system status and tools for administrators." />
      <div className="grid gap-5 lg:grid-cols-2">
        <div className="space-y-5">
          <ProfileCard />
          <AdminCard />
        </div>
        <SystemCard />
      </div>
      <div className="mt-5">
        <Notice tone="info">Your sign-in token is stored in this browser’s local storage. Log out on shared computers.</Notice>
      </div>
    </>
  )
}
