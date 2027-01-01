import { useState } from 'react'
import { Link, useNavigate } from 'react-router-dom'

import { errorMessage } from '@/api/client'
import { useCreateWatchlist, useWatchlists } from '@/api/queries'
import { TargetPicker } from '@/components/TargetPicker'
import { Chip } from '@/components/badges'
import { useToast } from '@/components/toast-context'
import { Async, Card, EmptyState, Field, PageHeader } from '@/components/ui'

function CreateForm() {
  const create = useCreateWatchlist()
  const toast = useToast()
  const navigate = useNavigate()
  const [name, setName] = useState('')
  const [description, setDescription] = useState('')
  const [targets, setTargets] = useState<{ tickers: string[]; sectors: string[] }>({ tickers: [], sectors: [] })

  const submit = async () => {
    try {
      const w = await create.mutateAsync({ name, description: description || null, ...targets })
      toast({ kind: 'success', title: `Created “${w.name}”` })
      navigate(`/watchlists/${w.id}`)
    } catch (error) {
      toast({ kind: 'error', title: 'Could not create the watchlist', body: errorMessage(error) })
    }
  }

  return (
    <Card title="New watchlist" subtitle="Follow stocks and sectors: see their news, sentiment history and get alerts.">
      <form
        className="space-y-4"
        onSubmit={(e) => {
          e.preventDefault()
          void submit()
        }}
      >
        <div className="grid gap-3 sm:grid-cols-2">
          <Field label="Name">
            <input className="input" required maxLength={120} value={name} onChange={(e) => setName(e.target.value)} placeholder="e.g. Banks I follow" />
          </Field>
          <Field label="Description (optional)">
            <input className="input" maxLength={500} value={description} onChange={(e) => setDescription(e.target.value)} />
          </Field>
        </div>
        <TargetPicker tickers={targets.tickers} sectors={targets.sectors} onChange={setTargets} />
        <button className="btn-primary" type="submit" disabled={create.isPending || name.trim() === ''}>
          {create.isPending ? 'Creating…' : 'Create watchlist'}
        </button>
      </form>
    </Card>
  )
}

export default function Watchlists() {
  const query = useWatchlists()
  return (
    <>
      <PageHeader title="Watchlists" subtitle="Your personal lists of stocks and sectors. Only you can see them." />
      <div className="space-y-5">
        <Async query={query}>
          {(lists) =>
            lists.length === 0 ? (
              <EmptyState title="You have no watchlists yet" hint="Create one below, or press “Watch” on any stock or sector page." />
            ) : (
              <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-3">
                {lists.map((w) => (
                  <Link key={w.id} to={`/watchlists/${w.id}`} className="card card-pad block transition hover:border-brand-500 hover:shadow">
                    <h2 className="font-semibold text-slate-900">{w.name}</h2>
                    {w.description && <p className="mt-0.5 line-clamp-1 text-sm text-slate-500">{w.description}</p>}
                    <p className="mt-2 text-xs text-slate-500">{w.items.length} item(s)</p>
                    <div className="mt-2 flex flex-wrap gap-1">
                      {w.items.slice(0, 8).map((i) => (
                        <Chip key={i.id}>{i.ticker ?? i.name}</Chip>
                      ))}
                      {w.items.length > 8 && <Chip>+{w.items.length - 8}</Chip>}
                    </div>
                  </Link>
                ))}
              </div>
            )
          }
        </Async>
        <CreateForm />
      </div>
    </>
  )
}
