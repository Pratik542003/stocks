import type { components } from './schema'

// Short aliases for the generated OpenAPI types (regenerate with `npm run gen:api`).
type S = components['schemas']

export type HealthResponse = S['HealthResponse']
export type UserRead = S['UserRead']
export type ProfileUpdate = S['ProfileUpdate']

export type NewsArticle = S['NewsArticleRead']
export type NewsArticleDetail = S['NewsArticleDetail']
export type NewsSource = S['NewsSourceRead']
export type SentimentSummary = S['SentimentSummary']
export type SentimentDetail = S['SentimentDetail']
export type DetectedCompany = S['DetectedCompany']
export type DetectedSector = S['DetectedSector']
export type ImpactAnalysis = S['ImpactAnalysisRead']
export type Assessment = S['AssessmentRead']
export type AssessmentItem = S['AssessmentItem']
export type AffectedStock = S['AffectedStock']
export type IngestResult = S['IngestResult']

export type Stock = S['StockRead']
export type StockDetail = S['StockDetail']
export type StockNewsItem = S['StockNewsItem']
export type Sector = S['SectorRead']
export type SentimentTimeline = S['SentimentTimeline']
export type DailySentiment = S['DailySentiment']

export type EventListItem = S['EventListItem']
export type EventTypeInfo = S['EventTypeInfo']

export type StockPrices = S['StockPrices']
export type PriceBar = S['PriceBarRead']
export type DataQuality = S['DataQuality']
export type Performance = S['PerformanceRead']
export type MarketOverview = S['MarketOverview']
export type MarketStatus = S['MarketStatusRead']
export type IndexSnapshot = S['IndexSnapshot']
export type Mover = S['Mover']
export type RefreshResult = S['RefreshResult']
export type RefreshRequest = S['RefreshRequest']

export type BacktestRun = S['BacktestRunRead']
export type BacktestRunRequest = S['BacktestRunRequest']
export type BacktestRow = S['BacktestResultRead']
export type BacktestResults = S['BacktestResults']

export type Watchlist = S['WatchlistRead']
export type WatchlistItem = S['WatchlistItemRead']
export type WatchlistCreate = S['WatchlistCreate']
export type WatchlistSentiment = S['WatchlistSentiment']
export type WatchedSentiment = S['WatchedSentiment']

export type Alert = S['AlertRead']
export type AlertCreate = S['AlertCreate']
export type AlertUpdate = S['AlertUpdate']
export type AlertEvent = S['AlertEventRead']
export type Delivery = S['DeliveryRead']
export type AlertRunResult = S['AlertRunResult']
export type TestNotificationResult = S['TestNotificationResult']

export type EventType = S['EventType']
export type ImpactLevel = S['ImpactLevel']
export type Direction = S['Direction']
export type TimeHorizon = S['TimeHorizon']
export type SentimentLabel = S['SentimentLabel']
export type AlertTrigger = S['AlertTrigger']
export type AlertChannel = S['AlertChannel']
export type PriceInterval = S['PriceInterval']

export interface Page<T> {
  items: T[]
  total: number
  page: number
  page_size: number
  pages: number
}

/** Shape of `BacktestRow.metrics` (the API types it as a free-form object). */
export interface BacktestMetrics {
  observations?: number
  articles?: number
  news_days?: number
  median_return_pct?: number | null
  median_abnormal_return_pct?: number | null
  share_positive_abnormal?: number | null
  reliability?: 'sufficient' | 'insufficient'
  min_sample?: number
  directional_scored?: number
  directional_hits?: number
  accuracy_ci95?: [number, number] | null
  accuracy_p_value?: number | null
  accuracy_of?: string
  flagged?: number
  flagged_outcomes?: {
    predicted_direction_move: number
    opposite_move: number
    no_meaningful_move: number
  }
  chance_false_positive_rate?: number | null
}

export interface BacktestExample {
  headline: string
  target: string
  predicted: string
  impact: string
  return_pct: number
  benchmark_pct: number
  abnormal_pct: number
  entry: string
}

/** Shape of `BacktestRun.summary`. */
export interface BacktestSummary {
  provider?: string
  is_synthetic?: boolean
  assessments?: number
  articles?: number
  target?: string
  benchmark?: string
  reaction_base?: string
  note?: string
  data_range?: { benchmark_first: string; benchmark_last: string }
  observations?: Record<string, number>
  skipped?: Record<string, Record<string, number>>
  examples?: { horizon: string | null; hits: BacktestExample[]; misses: BacktestExample[] }
}

/** Messages the WebSocket server sends (see backend app/api/ws.py). */
export type LiveMessage =
  | { type: 'hello'; server_time: string; authenticated: boolean; note: string }
  | {
      type: 'authenticated'
      user_id: number
      unread_alerts: number
      recent_unread: { event_id: number; title: string; severity: string | null; created_at: string }[]
    }
  | {
      type: 'subscribed'
      tickers: string[]
      sectors: string[]
      all: boolean
    }
  | {
      type: 'news'
      article_id: number
      headline: string
      url: string
      source: string
      published_at: string
      event_type: string | null
      impact_level: ImpactLevel
      tone: string | null
      tickers: string[]
      sectors: string[]
      is_estimate: boolean
      note: string
    }
  | {
      type: 'alert'
      title: string
      body: string
      severity: string | null
      url: string | null
      sent_at: string
      event_id?: number
      trigger?: string
      alert_name?: string
    }
  | { type: 'heartbeat' | 'pong'; server_time: string }
  | { type: 'error'; code: string }
