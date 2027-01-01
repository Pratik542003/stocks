import { keepPreviousData, useMutation, useQuery, useQueryClient } from '@tanstack/react-query'

import { api, clean } from './client'
import type {
  Alert,
  AlertCreate,
  AlertEvent,
  AlertRunResult,
  AlertTrigger,
  AlertUpdate,
  AssessmentItem,
  BacktestResults,
  BacktestRun,
  BacktestRunRequest,
  EventListItem,
  EventTypeInfo,
  HealthResponse,
  IngestResult,
  MarketOverview,
  MarketStatus,
  NewsArticle,
  NewsArticleDetail,
  NewsSource,
  Page,
  PriceInterval,
  ProfileUpdate,
  RefreshRequest,
  RefreshResult,
  Sector,
  SentimentLabel,
  SentimentTimeline,
  Stock,
  StockDetail,
  StockNewsItem,
  StockPrices,
  TestNotificationResult,
  UserRead,
  Watchlist,
  WatchlistCreate,
  WatchlistSentiment,
  AlertChannel,
} from './types'

const get = async <T>(url: string, params?: Record<string, string | number | boolean | null | undefined>) =>
  (await api.get<T>(url, { params: params ? clean(params) : undefined })).data

// --- health & reference data ---------------------------------------------------------------

export const useHealth = () =>
  useQuery({ queryKey: ['health'], queryFn: () => get<HealthResponse>('/health'), refetchInterval: 60_000, retry: false })

export const useSectors = () =>
  useQuery({ queryKey: ['sectors'], queryFn: () => get<Sector[]>('/sectors'), staleTime: 10 * 60_000 })

export const useNewsSources = () =>
  useQuery({ queryKey: ['news-sources'], queryFn: () => get<NewsSource[]>('/news/sources'), staleTime: 10 * 60_000 })

export const useEventTypes = () =>
  useQuery({ queryKey: ['event-types'], queryFn: () => get<EventTypeInfo[]>('/events/types'), staleTime: 10 * 60_000 })

// --- news -------------------------------------------------------------------------------------

export interface NewsFilters {
  q?: string
  source?: string
  sentiment?: SentimentLabel | ''
  ticker?: string
  sector?: string
  published_from?: string
  published_to?: string
  include_sample?: boolean
  include_duplicates?: boolean
  sort_by?: 'published_at' | 'fetched_at' | 'sentiment_score' | 'impact_score'
  order?: 'asc' | 'desc'
  page?: number
  page_size?: number
}

export const useNews = (filters: NewsFilters, options?: { refetchInterval?: number }) =>
  useQuery({
    queryKey: ['news', filters],
    queryFn: () => get<Page<NewsArticle>>('/news', { ...filters }),
    placeholderData: keepPreviousData,
    refetchInterval: options?.refetchInterval,
  })

export const useArticle = (id: number) =>
  useQuery({ queryKey: ['article', id], queryFn: () => get<NewsArticleDetail>(`/news/${id}`), enabled: Number.isFinite(id) })

// --- stocks -----------------------------------------------------------------------------------

export interface StockFilters {
  q?: string
  sector?: string
  index?: 'NIFTY50' | 'NIFTYBANK' | 'SENSEX' | ''
  page?: number
  page_size?: number
}

export const useStocks = (filters: StockFilters) =>
  useQuery({
    queryKey: ['stocks', filters],
    queryFn: () => get<Page<Stock>>('/stocks', { ...filters }),
    placeholderData: keepPreviousData,
  })

export const useStock = (ticker: string) =>
  useQuery({ queryKey: ['stock', ticker], queryFn: () => get<StockDetail>(`/stocks/${ticker}`), retry: false })

export const useStockPrices = (ticker: string, interval: PriceInterval, days: number) =>
  useQuery({
    queryKey: ['stock-prices', ticker, interval, days],
    queryFn: () => get<StockPrices>(`/stocks/${ticker}/prices`, { interval, days, limit: 5000 }),
    placeholderData: keepPreviousData,
  })

export const useStockNews = (ticker: string, page: number) =>
  useQuery({
    queryKey: ['stock-news', ticker, page],
    queryFn: () => get<Page<StockNewsItem>>(`/stocks/${ticker}/news`, { page, page_size: 10 }),
    placeholderData: keepPreviousData,
  })

export const useStockSentiment = (ticker: string, days: number) =>
  useQuery({
    queryKey: ['stock-sentiment', ticker, days],
    queryFn: () => get<SentimentTimeline>(`/stocks/${ticker}/sentiment`, { days }),
  })

export const useStockImpact = (ticker: string, days: number, page: number) =>
  useQuery({
    queryKey: ['stock-impact', ticker, days, page],
    queryFn: () => get<Page<AssessmentItem>>(`/stocks/${ticker}/impact`, { days, page, page_size: 10 }),
    placeholderData: keepPreviousData,
  })

// --- sectors ----------------------------------------------------------------------------------

export const useSectorSentiment = (slug: string, days: number) =>
  useQuery({
    queryKey: ['sector-sentiment', slug, days],
    queryFn: () => get<SentimentTimeline>(`/sectors/${slug}/sentiment`, { days }),
  })

export const useSectorImpact = (slug: string, days: number, page: number) =>
  useQuery({
    queryKey: ['sector-impact', slug, days, page],
    queryFn: () => get<Page<AssessmentItem>>(`/sectors/${slug}/impact`, { days, page, page_size: 10 }),
    placeholderData: keepPreviousData,
  })

// --- market -----------------------------------------------------------------------------------

export const useMarketOverview = () =>
  useQuery({
    queryKey: ['market-overview'],
    queryFn: () => get<MarketOverview>('/market/overview'),
    refetchInterval: 60_000,
  })

export const useMarketStatus = () =>
  useQuery({ queryKey: ['market-status'], queryFn: () => get<MarketStatus>('/market/status'), refetchInterval: 60_000 })

export const useMarketSentiment = (days: number) =>
  useQuery({
    queryKey: ['market-sentiment', days],
    queryFn: () => get<SentimentTimeline>('/market/sentiment', { days }),
    placeholderData: keepPreviousData,
  })

// --- events -----------------------------------------------------------------------------------

export const useEvents = (eventType: string, page: number) =>
  useQuery({
    queryKey: ['events', eventType, page],
    queryFn: () => get<Page<EventListItem>>('/events', { event_type: eventType, page, page_size: 15 }),
    placeholderData: keepPreviousData,
  })

// --- backtest ---------------------------------------------------------------------------------

export const useBacktestRuns = () =>
  useQuery({ queryKey: ['backtest-runs'], queryFn: () => get<BacktestRun[]>('/backtest/runs', { limit: 20 }) })

export const useBacktestResults = (runId: string | undefined) =>
  useQuery({
    queryKey: ['backtest-results', runId ?? 'latest'],
    queryFn: () => get<BacktestResults>('/backtest/results', { run_id: runId }),
    // A run that is still going is polled until it finishes.
    refetchInterval: (query) => {
      const status = query.state.data?.run?.status
      return status === 'pending' || status === 'running' ? 3000 : false
    },
  })

export const useRunBacktest = () => {
  const qc = useQueryClient()
  return useMutation({
    mutationFn: async (body: BacktestRunRequest) => (await api.post<BacktestRun>('/backtest/run', body)).data,
    onSuccess: () => {
      void qc.invalidateQueries({ queryKey: ['backtest-runs'] })
      void qc.invalidateQueries({ queryKey: ['backtest-results'] })
    },
  })
}

// --- watchlists -------------------------------------------------------------------------------

export const useWatchlists = (enabled = true) =>
  useQuery({ queryKey: ['watchlists'], queryFn: () => get<Watchlist[]>('/watchlists'), enabled })

export const useWatchlist = (id: number) =>
  useQuery({ queryKey: ['watchlist', id], queryFn: () => get<Watchlist>(`/watchlists/${id}`), retry: false })

export const useWatchlistNews = (id: number, page: number) =>
  useQuery({
    queryKey: ['watchlist-news', id, page],
    queryFn: () => get<Page<NewsArticle>>(`/watchlists/${id}/news`, { page, page_size: 10 }),
    placeholderData: keepPreviousData,
  })

export const useWatchlistSentiment = (id: number, days: number) =>
  useQuery({
    queryKey: ['watchlist-sentiment', id, days],
    queryFn: () => get<WatchlistSentiment>(`/watchlists/${id}/sentiment`, { days }),
  })

const useInvalidate = () => {
  const qc = useQueryClient()
  return (...keys: string[]) => Promise.all(keys.map((k) => qc.invalidateQueries({ queryKey: [k] })))
}

export const useCreateWatchlist = () => {
  const invalidate = useInvalidate()
  return useMutation({
    mutationFn: async (body: WatchlistCreate) => (await api.post<Watchlist>('/watchlists', body)).data,
    onSuccess: () => invalidate('watchlists'),
  })
}

export const useUpdateWatchlist = (id: number) => {
  const invalidate = useInvalidate()
  return useMutation({
    mutationFn: async (body: { name?: string; description?: string | null }) =>
      (await api.patch<Watchlist>(`/watchlists/${id}`, body)).data,
    onSuccess: () => invalidate('watchlists', 'watchlist'),
  })
}

export const useDeleteWatchlist = () => {
  const invalidate = useInvalidate()
  return useMutation({
    mutationFn: async (id: number) => {
      await api.delete(`/watchlists/${id}`)
    },
    onSuccess: () => invalidate('watchlists', 'alerts'),
  })
}

export const useAddWatchlistItem = (id: number) => {
  const invalidate = useInvalidate()
  return useMutation({
    mutationFn: async (body: { ticker?: string; sector?: string }) =>
      (await api.post<Watchlist>(`/watchlists/${id}/items`, body)).data,
    onSuccess: () => invalidate('watchlists', 'watchlist', 'watchlist-news', 'watchlist-sentiment'),
  })
}

export const useRemoveWatchlistItem = (id: number) => {
  const invalidate = useInvalidate()
  return useMutation({
    mutationFn: async (itemId: number) => (await api.delete<Watchlist>(`/watchlists/${id}/items/${itemId}`)).data,
    onSuccess: () => invalidate('watchlists', 'watchlist', 'watchlist-news', 'watchlist-sentiment'),
  })
}

// --- alerts -----------------------------------------------------------------------------------

export const useAlerts = () => useQuery({ queryKey: ['alerts'], queryFn: () => get<Alert[]>('/alerts') })

/** Unread notification count for the header bell. */
export const useUnreadCount = (enabled: boolean) =>
  useQuery({
    queryKey: ['alert-events', 'unread-count'],
    queryFn: async () => (await get<Page<AlertEvent>>('/alerts/events', { unread_only: true, page_size: 1 })).total,
    enabled,
    refetchInterval: 60_000,
  })

export const useAlertEvents = (page: number, unreadOnly: boolean, trigger: AlertTrigger | '') =>
  useQuery({
    queryKey: ['alert-events', page, unreadOnly, trigger],
    queryFn: () =>
      get<Page<AlertEvent>>('/alerts/events', { page, page_size: 10, unread_only: unreadOnly, trigger_type: trigger }),
    placeholderData: keepPreviousData,
  })

export const useCreateAlert = () => {
  const invalidate = useInvalidate()
  return useMutation({
    mutationFn: async (body: AlertCreate) => (await api.post<Alert>('/alerts', body)).data,
    onSuccess: () => invalidate('alerts'),
  })
}

export const useUpdateAlert = () => {
  const invalidate = useInvalidate()
  return useMutation({
    mutationFn: async ({ id, body }: { id: number; body: AlertUpdate }) =>
      (await api.patch<Alert>(`/alerts/${id}`, body)).data,
    onSuccess: () => invalidate('alerts'),
  })
}

export const useDeleteAlert = () => {
  const invalidate = useInvalidate()
  return useMutation({
    mutationFn: async (id: number) => {
      await api.delete(`/alerts/${id}`)
    },
    onSuccess: () => invalidate('alerts', 'alert-events'),
  })
}

export const useMarkRead = () => {
  const invalidate = useInvalidate()
  return useMutation({
    mutationFn: async (id: number | 'all') =>
      id === 'all' ? (await api.post('/alerts/events/read-all')).data : (await api.post(`/alerts/events/${id}/read`)).data,
    onSuccess: () => invalidate('alert-events'),
  })
}

export const useTestNotification = () =>
  useMutation({
    mutationFn: async (channels: AlertChannel[]) =>
      (await api.post<TestNotificationResult>('/alerts/test', { channels })).data,
  })

// --- profile & admin tools --------------------------------------------------------------------

export const useUpdateProfile = () => {
  const qc = useQueryClient()
  return useMutation({
    mutationFn: async (body: ProfileUpdate) => (await api.patch<UserRead>('/auth/me', body)).data,
    onSuccess: (user) => qc.setQueryData(['me'], user),
  })
}

/** Admin-only endpoints answer 403 to everyone else; the UI shows that message as-is. */
export const useAdminActions = () => ({
  ingest: useMutation({
    mutationFn: async (sources?: string[]) =>
      (await api.post<IngestResult[]>('/news/ingest', { sources: sources?.length ? sources : null })).data,
  }),
  refreshPrices: useMutation({
    mutationFn: async (body: RefreshRequest) => (await api.post<RefreshResult>('/market/refresh', body)).data,
  }),
  evaluateAlerts: useMutation({
    mutationFn: async () => (await api.post<AlertRunResult>('/alerts/evaluate')).data,
  }),
  runEntities: useMutation({ mutationFn: async () => (await api.post('/entities/run', {})).data }),
  runSentiment: useMutation({ mutationFn: async () => (await api.post('/sentiment/run', {})).data }),
  runImpact: useMutation({ mutationFn: async () => (await api.post('/impact/run', {})).data }),
})
