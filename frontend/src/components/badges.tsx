import type { ReactNode } from 'react'

import type { DataQuality, Direction, ImpactLevel, MarketStatus, SentimentLabel } from '@/api/types'
import { DIRECTION_ARROW, DIRECTION_STYLE, IMPACT_STYLE, SENTIMENT_STYLE } from '@/lib/constants'
import { fmtSigned, scoreClass } from '@/lib/format'

export function Pill({ className = '', title, children }: { className?: string; title?: string; children: ReactNode }) {
  return (
    <span
      title={title}
      className={`inline-flex items-center gap-1 whitespace-nowrap rounded-full px-2 py-0.5 text-xs font-medium ring-1 ring-inset ${className}`}
    >
      {children}
    </span>
  )
}

export const SentimentBadge = ({ label }: { label: SentimentLabel }) => (
  <Pill className={SENTIMENT_STYLE[label]} title="Tone of the wording (model reading), not a price forecast">
    {label}
  </Pill>
)

export const ImpactBadge = ({ level }: { level: ImpactLevel }) => (
  <Pill className={IMPACT_STYLE[level]} title="Estimated market impact (rule-based estimate)">
    {level} impact
  </Pill>
)

export const DirectionBadge = ({ direction }: { direction: Direction }) => (
  <Pill className={DIRECTION_STYLE[direction]} title="Expected direction of the effect (an estimate)">
    <span aria-hidden>{DIRECTION_ARROW[direction]}</span>
    {direction}
  </Pill>
)

/** Marks anything model-produced, so estimates are never mistaken for observed data. */
export const EstimateTag = ({ children = 'Model estimate' }: { children?: ReactNode }) => (
  <span
    className="inline-flex items-center rounded border border-dashed border-violet-300 bg-violet-50 px-1.5 py-0.5 text-[11px] font-medium text-violet-700"
    title="Produced by rules and models. Not a forecast and not investment advice."
  >
    {children}
  </span>
)

/** Marks values that were measured (prices, returns). */
export const ObservedTag = ({ children = 'Observed' }: { children?: ReactNode }) => (
  <span
    className="inline-flex items-center rounded border border-slate-300 bg-slate-50 px-1.5 py-0.5 text-[11px] font-medium text-slate-600"
    title="Measured from market data"
  >
    {children}
  </span>
)

const DATA_STATUS: Record<DataQuality['status'], { label: string; style: string }> = {
  delayed: { label: 'Delayed data', style: 'bg-sky-50 text-sky-800 ring-sky-200' },
  stale: { label: 'Stale data', style: 'bg-amber-100 text-amber-900 ring-amber-300' },
  unavailable: { label: 'No data', style: 'bg-slate-100 text-slate-600 ring-slate-200' },
  synthetic: { label: 'Synthetic demo data', style: 'bg-fuchsia-100 text-fuchsia-900 ring-fuchsia-300' },
}

export const DataStatusBadge = ({ data }: { data: DataQuality }) => (
  <Pill className={DATA_STATUS[data.status].style} title={data.note}>
    {DATA_STATUS[data.status].label}
  </Pill>
)

export function MarketStateBadge({ market }: { market: MarketStatus }) {
  const style =
    market.state === 'open'
      ? 'bg-emerald-100 text-emerald-800 ring-emerald-200'
      : market.state === 'pre_open'
        ? 'bg-amber-100 text-amber-800 ring-amber-200'
        : 'bg-slate-200 text-slate-700 ring-slate-300'
  const label = { open: 'Market open', pre_open: 'Pre-open', closed: 'Market closed' }[market.state]
  const reason = market.reason ? { weekend: 'weekend', holiday: 'holiday', before_open: 'before open', after_close: 'after close' }[market.reason] : null
  return (
    <Pill className={style}>
      <span className={`h-1.5 w-1.5 rounded-full ${market.state === 'open' ? 'animate-pulse bg-emerald-500' : 'bg-slate-400'}`} aria-hidden />
      {label}
      {reason && <span className="font-normal opacity-80">· {reason}</span>}
    </Pill>
  )
}

/** -100..+100 score as a centred bar; the number is always printed next to it. */
export function ScoreBar({ score, className = '' }: { score: number | null | undefined; className?: string }) {
  if (score === null || score === undefined) return <span className="text-xs text-slate-400">no score</span>
  const pct = Math.min(Math.abs(score), 100) / 2
  return (
    <div className={`flex items-center gap-2 ${className}`} title="Sentiment score, -100 to +100">
      <div className="relative h-2 w-24 rounded-full bg-slate-100" aria-hidden>
        <div className="absolute inset-y-0 left-1/2 w-px bg-slate-300" />
        <div
          className={`absolute inset-y-0 rounded-full ${score >= 0 ? 'left-1/2 bg-emerald-500' : 'right-1/2 bg-red-500'}`}
          style={{ width: `${pct}%` }}
        />
      </div>
      <span className={`w-10 text-xs font-semibold tabular-nums ${scoreClass(score)}`}>{fmtSigned(score, 0)}</span>
    </div>
  )
}

export function ProbabilityBars({ probabilities }: { probabilities: { positive: number; negative: number; neutral: number } }) {
  const rows = [
    ['Positive', probabilities.positive, 'bg-emerald-500'],
    ['Neutral', probabilities.neutral, 'bg-slate-400'],
    ['Negative', probabilities.negative, 'bg-red-500'],
  ] as const
  return (
    <dl className="space-y-1.5">
      {rows.map(([name, value, color]) => (
        <div key={name} className="flex items-center gap-2 text-xs">
          <dt className="w-16 text-slate-600">{name}</dt>
          <dd className="flex flex-1 items-center gap-2">
            <span className="h-2 flex-1 rounded-full bg-slate-100">
              <span className={`block h-2 rounded-full ${color}`} style={{ width: `${Math.round(value * 100)}%` }} />
            </span>
            <span className="w-10 text-right tabular-nums text-slate-700">{(value * 100).toFixed(0)}%</span>
          </dd>
        </div>
      ))}
    </dl>
  )
}

export const Chip = ({ children, className = '', title }: { children: ReactNode; className?: string; title?: string }) => (
  <span title={title} className={`inline-flex items-center rounded-md bg-slate-100 px-1.5 py-0.5 text-xs text-slate-700 ${className}`}>
    {children}
  </span>
)
