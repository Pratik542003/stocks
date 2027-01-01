import type { AlertChannel, AlertTrigger, Direction, ImpactLevel, SentimentLabel, TimeHorizon } from '@/api/types'

export const DISCLAIMER =
  'Sentiment and impact figures are model-based estimates for research and education. They are not guaranteed outcomes and not investment advice.'

export const IMPACT_LEVELS: ImpactLevel[] = ['Very High', 'High', 'Moderate', 'Low', 'Negligible']
export const SENTIMENTS: SentimentLabel[] = ['Positive', 'Neutral', 'Negative']
export const DIRECTIONS: Direction[] = ['Bullish', 'Bearish', 'Neutral', 'Mixed']
export const HORIZONS: TimeHorizon[] = ['Intraday', '1-3 days', '1 week', '1 month', 'Long term']

export const IMPACT_STYLE: Record<ImpactLevel, string> = {
  'Very High': 'bg-red-100 text-red-800 ring-red-200',
  High: 'bg-orange-100 text-orange-800 ring-orange-200',
  Moderate: 'bg-amber-100 text-amber-800 ring-amber-200',
  Low: 'bg-sky-100 text-sky-800 ring-sky-200',
  Negligible: 'bg-slate-100 text-slate-600 ring-slate-200',
}

export const DIRECTION_STYLE: Record<Direction, string> = {
  Bullish: 'bg-emerald-100 text-emerald-800 ring-emerald-200',
  Bearish: 'bg-red-100 text-red-800 ring-red-200',
  Neutral: 'bg-slate-100 text-slate-700 ring-slate-200',
  Mixed: 'bg-violet-100 text-violet-800 ring-violet-200',
}

export const DIRECTION_ARROW: Record<Direction, string> = {
  Bullish: '▲',
  Bearish: '▼',
  Neutral: '●',
  Mixed: '◆',
}

export const SENTIMENT_STYLE: Record<SentimentLabel, string> = {
  Positive: 'bg-emerald-100 text-emerald-800 ring-emerald-200',
  Negative: 'bg-red-100 text-red-800 ring-red-200',
  Neutral: 'bg-slate-100 text-slate-700 ring-slate-200',
}

export const SENTIMENT_COLOR = { Positive: '#10b981', Negative: '#ef4444', Neutral: '#94a3b8' } as const

export const TRIGGERS: Record<AlertTrigger, { label: string; help: string; needsWatchlist: boolean }> = {
  high_impact_news: {
    label: 'High-impact news',
    help: 'An estimated impact at or above your chosen level (default High) on any tracked stock or sector, or only those on a watchlist.',
    needsWatchlist: false,
  },
  watchlist_news: {
    label: 'Watchlist news',
    help: 'Any news that mentions a stock or sector on the chosen watchlist.',
    needsWatchlist: true,
  },
  sentiment_change: {
    label: 'Sentiment change',
    help: 'News sentiment for a watchlist item moved by at least the threshold versus its recent baseline. Needs enough articles on both sides.',
    needsWatchlist: true,
  },
  regulatory_announcement: {
    label: 'Regulatory announcement',
    help: 'RBI or SEBI items, or news classified as a regulatory action. Optionally limited to a watchlist.',
    needsWatchlist: false,
  },
  earnings_announcement: {
    label: 'Earnings / results',
    help: 'Results or earnings news that names a tracked company (or one on the chosen watchlist).',
    needsWatchlist: false,
  },
  global_event: {
    label: 'Global event',
    help: 'Fed policy, global economy, geopolitical or crude-oil events with a sector impact estimate at or above your level (default Moderate).',
    needsWatchlist: false,
  },
}

export const CHANNELS: Record<AlertChannel, { label: string; help: string }> = {
  websocket: { label: 'In-app (WebSocket)', help: 'Instant while this page is open; always saved to your notification history.' },
  email: { label: 'Email', help: 'Needs SMTP configured on the server.' },
  telegram: { label: 'Telegram', help: 'Needs a Telegram chat id saved in Settings and a bot token on the server.' },
}

export const PRICE_INTERVALS = [
  { value: '1d', label: 'Daily', ranges: [30, 90, 180, 365, 730] },
  { value: '1h', label: '1 hour', ranges: [5, 15, 30, 90] },
  { value: '15m', label: '15 min', ranges: [2, 5, 10, 30] },
] as const
