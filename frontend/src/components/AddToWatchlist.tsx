import { useQueryClient } from '@tanstack/react-query'
import { useState } from 'react'
import { Link } from 'react-router-dom'

import { api, errorMessage } from '@/api/client'
import { useWatchlists } from '@/api/queries'
import { useAuth } from '@/auth/context'

import { useToast } from './toast-context'

/** Adds a stock (`ticker`) or a sector (`sector`) to one of the signed-in user's watchlists. */
export function AddToWatchlist({ ticker, sector }: { ticker?: string; sector?: string }) {
  const { isAuthenticated } = useAuth()
  const lists = useWatchlists(isAuthenticated)
  const qc = useQueryClient()
  const toast = useToast()
  const [selected, setSelected] = useState('')
  const [busy, setBusy] = useState(false)

  if (!isAuthenticated) {
    return (
      <Link to="/login" className="btn-secondary">
        ★ Log in to watch
      </Link>
    )
  }
  if (!lists.data) return null
  if (lists.data.length === 0) {
    return (
      <Link to="/watchlists" className="btn-secondary">
        ★ Create a watchlist
      </Link>
    )
  }

  const watched = lists.data.filter((w) => w.items.some((i) => (ticker ? i.ticker === ticker : i.kind === 'sector' && i.sector === sector)))
  const target = selected || String(lists.data[0].id)

  const add = async () => {
    setBusy(true)
    try {
      await api.post(`/watchlists/${target}/items`, ticker ? { ticker } : { sector })
      await qc.invalidateQueries({ queryKey: ['watchlists'] })
      toast({ kind: 'success', title: `Added ${ticker ?? sector} to your watchlist` })
    } catch (error) {
      toast({ kind: 'error', title: 'Could not add it', body: errorMessage(error) })
    } finally {
      setBusy(false)
    }
  }

  return (
    <div className="flex items-center gap-2">
      <select className="input w-40" aria-label="Watchlist" value={target} onChange={(e) => setSelected(e.target.value)}>
        {lists.data.map((w) => (
          <option key={w.id} value={w.id}>
            {w.name}
          </option>
        ))}
      </select>
      <button className="btn-secondary" disabled={busy} onClick={() => void add()}>
        ★ Watch
      </button>
      {watched.length > 0 && <span className="text-xs text-slate-500">on {watched.map((w) => w.name).join(', ')}</span>}
    </div>
  )
}
