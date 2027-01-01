import { createContext, useContext } from 'react'

import { API_BASE } from '@/api/client'
import type { LiveMessage } from '@/api/types'

export type LiveStatus = 'connecting' | 'open' | 'closed'
export type LiveNews = Extract<LiveMessage, { type: 'news' }>

export interface LiveState {
  status: LiveStatus
  /** Newest first; high-impact articles only (the server filters), each labelled as an estimate. */
  news: LiveNews[]
  /** The current public-news filter; `all` means everything the server broadcasts. */
  subscription: { tickers: string[]; sectors: string[]; all: boolean }
  subscribe: (tickers: string[], sectors: string[]) => void
  clearSubscription: () => void
}

export const LiveContext = createContext<LiveState | null>(null)

export const useLive = (): LiveState => {
  const ctx = useContext(LiveContext)
  if (!ctx) throw new Error('useLive must be used inside <LiveProvider>')
  return ctx
}

export const liveUrl = (): string => {
  if (API_BASE) return `${API_BASE.replace(/^http/, 'ws')}/ws/market-updates`
  const scheme = window.location.protocol === 'https:' ? 'wss' : 'ws'
  return `${scheme}://${window.location.host}/ws/market-updates`
}
