import { useQueryClient } from '@tanstack/react-query'
import { useCallback, useEffect, useMemo, useRef, useState, type ReactNode } from 'react'

import { tokenStore } from '@/api/client'
import type { LiveMessage } from '@/api/types'
import { useAuth } from '@/auth/context'
import { useToast } from '@/components/toast-context'

import { LiveContext, liveUrl, type LiveNews, type LiveState, type LiveStatus } from './context'

const MAX_NEWS = 30
const MAX_BACKOFF_MS = 30_000

/**
 * One WebSocket for the whole app (`/ws/market-updates`). It reconnects with backoff, authenticates
 * when logged in (so private alerts arrive), and re-applies the public-news filter after a reconnect.
 */
export function LiveProvider({ children }: { children: ReactNode }) {
  const { user } = useAuth()
  const toast = useToast()
  const qc = useQueryClient()
  const [status, setStatus] = useState<LiveStatus>('connecting')
  const [news, setNews] = useState<LiveNews[]>([])
  const [subscription, setSubscription] = useState<LiveState['subscription']>({ tickers: [], sectors: [], all: true })

  const socket = useRef<WebSocket | null>(null)
  const filter = useRef<{ tickers: string[]; sectors: string[] } | null>(null)
  const userId = user?.id ?? null

  const send = useCallback((payload: object) => {
    if (socket.current?.readyState === WebSocket.OPEN) socket.current.send(JSON.stringify(payload))
  }, [])

  const handle = useCallback(
    (message: LiveMessage) => {
      switch (message.type) {
        case 'news':
          setNews((all) => [message, ...all.filter((n) => n.article_id !== message.article_id)].slice(0, MAX_NEWS))
          void qc.invalidateQueries({ queryKey: ['news'] })
          break
        case 'alert':
          toast({ kind: 'alert', title: message.title, body: message.body, duration: 12_000 })
          void qc.invalidateQueries({ queryKey: ['alert-events'] })
          break
        case 'subscribed':
          setSubscription({ tickers: message.tickers, sectors: message.sectors, all: message.all })
          break
        default:
          break
      }
    },
    [qc, toast],
  )

  useEffect(() => {
    let closedByUs = false
    let attempt = 0
    let retryTimer: number | undefined

    const connect = () => {
      setStatus('connecting')
      const ws = new WebSocket(liveUrl())
      socket.current = ws

      ws.onopen = () => {
        attempt = 0
        setStatus('open')
        const token = tokenStore.get()
        if (token) ws.send(JSON.stringify({ action: 'auth', token }))
        if (filter.current) ws.send(JSON.stringify({ action: 'subscribe', ...filter.current }))
      }
      ws.onmessage = (event: MessageEvent<string>) => {
        try {
          handle(JSON.parse(event.data) as LiveMessage)
        } catch {
          /* ignore a malformed frame */
        }
      }
      ws.onclose = (event) => {
        setStatus('closed')
        if (closedByUs || event.code === 1008) return // 1008: origin or auth refused; retrying will not help
        const delay = Math.min(1000 * 2 ** attempt++, MAX_BACKOFF_MS)
        retryTimer = window.setTimeout(connect, delay)
      }
      ws.onerror = () => ws.close()
    }

    connect()
    return () => {
      closedByUs = true
      window.clearTimeout(retryTimer)
      socket.current?.close()
    }
    // Reconnect when the logged-in user changes so the server always knows who is listening.
  }, [userId, handle])

  const subscribe = useCallback(
    (tickers: string[], sectors: string[]) => {
      filter.current = { tickers, sectors }
      send({ action: 'subscribe', tickers, sectors })
    },
    [send],
  )

  const clearSubscription = useCallback(() => {
    filter.current = null
    send({ action: 'unsubscribe' })
  }, [send])

  const value = useMemo<LiveState>(
    () => ({ status, news, subscription, subscribe, clearSubscription }),
    [status, news, subscription, subscribe, clearSubscription],
  )
  return <LiveContext.Provider value={value}>{children}</LiveContext.Provider>
}
