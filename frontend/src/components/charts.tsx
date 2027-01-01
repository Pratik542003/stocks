import { Area, Bar, BarChart, CartesianGrid, Cell, ComposedChart, ReferenceLine, ResponsiveContainer, Tooltip, XAxis, YAxis } from 'recharts'

import type { DailySentiment, PriceBar, PriceInterval } from '@/api/types'
import { SENTIMENT_COLOR } from '@/lib/constants'
import { fmtCompact, fmtPct, fmtPrice, formatDate, formatDateTime, formatDayKey, formatTime } from '@/lib/format'

type TipProps = { active?: boolean; payload?: readonly { payload?: unknown }[] }

const AXIS = { fontSize: 11, fill: '#64748b' }
const GRID = '#e2e8f0'

// --- price chart ------------------------------------------------------------------------------

interface PricePoint extends PriceBar {
  t: number
}

function PriceTooltip({ active, payload }: TipProps) {
  const p = active ? (payload?.[0]?.payload as PricePoint | undefined) : undefined
  if (!p) return null
  return (
    <div className="rounded-lg border border-slate-200 bg-white p-2.5 text-xs shadow-lg">
      <p className="font-semibold text-slate-800">{formatDateTime(p.ts)}</p>
      <dl className="mt-1 grid grid-cols-[auto_auto] gap-x-4 gap-y-0.5 tabular-nums">
        <dt className="text-slate-500">Open</dt>
        <dd className="text-right">{fmtPrice(p.open)}</dd>
        <dt className="text-slate-500">High</dt>
        <dd className="text-right">{fmtPrice(p.high)}</dd>
        <dt className="text-slate-500">Low</dt>
        <dd className="text-right">{fmtPrice(p.low)}</dd>
        <dt className="text-slate-500">Close</dt>
        <dd className="text-right font-semibold">{fmtPrice(p.close)}</dd>
        {p.pct_change !== null && p.pct_change !== undefined && (
          <>
            <dt className="text-slate-500">Change</dt>
            <dd className={`text-right ${p.pct_change >= 0 ? 'text-emerald-600' : 'text-red-600'}`}>{fmtPct(p.pct_change)}</dd>
          </>
        )}
        <dt className="text-slate-500">Volume</dt>
        <dd className="text-right">{fmtCompact(p.volume)}</dd>
      </dl>
      {!p.is_final && <p className="mt-1 text-amber-700">Still forming: may change</p>}
    </div>
  )
}

/** Close price (area) with volume (bars). Trading days are evenly spaced, so weekends leave no gaps. */
export function PriceChart({ bars, interval }: { bars: PriceBar[]; interval: PriceInterval }) {
  const data: PricePoint[] = bars.map((b) => ({ ...b, t: new Date(b.ts).getTime() }))
  const rising = data.length < 2 || data[data.length - 1].close >= data[0].close
  const color = rising ? '#059669' : '#dc2626'
  const lows = data.map((d) => d.low ?? d.close)
  const highs = data.map((d) => d.high ?? d.close)
  const min = Math.min(...lows)
  const max = Math.max(...highs)
  const pad = (max - min) * 0.08 || 1
  const maxVolume = Math.max(...data.map((d) => d.volume ?? 0), 1)

  const intradayTick = (ts: string) => `${formatDate(ts).slice(0, 6)} ${formatTime(ts).replace(' IST', '')}`
  const dailyTick = (ts: string) => formatDate(ts).slice(0, 6)

  return (
    <div className="h-80 w-full" role="img" aria-label="Price chart">
      <ResponsiveContainer>
        <ComposedChart data={data} margin={{ top: 8, right: 8, bottom: 0, left: 0 }}>
          <defs>
            <linearGradient id="priceFill" x1="0" y1="0" x2="0" y2="1">
              <stop offset="0%" stopColor={color} stopOpacity={0.25} />
              <stop offset="100%" stopColor={color} stopOpacity={0} />
            </linearGradient>
          </defs>
          <CartesianGrid stroke={GRID} strokeDasharray="3 3" vertical={false} />
          <XAxis dataKey="ts" tick={AXIS} tickFormatter={interval === '1d' ? dailyTick : intradayTick} minTickGap={48} tickLine={false} axisLine={{ stroke: GRID }} />
          <YAxis yAxisId="price" orientation="right" domain={[min - pad, max + pad]} tick={AXIS} tickFormatter={(v: number) => fmtPrice(v)} width={64} tickLine={false} axisLine={false} />
          <YAxis yAxisId="volume" hide domain={[0, maxVolume * 4]} />
          <Tooltip content={PriceTooltip} />
          <Bar yAxisId="volume" dataKey="volume" fill="#cbd5e1" isAnimationActive={false} />
          <Area yAxisId="price" type="monotone" dataKey="close" stroke={color} strokeWidth={2} fill="url(#priceFill)" dot={false} isAnimationActive={false} />
        </ComposedChart>
      </ResponsiveContainer>
    </div>
  )
}

// --- sentiment chart --------------------------------------------------------------------------

function SentimentTooltip({ active, payload }: TipProps) {
  const d = active ? (payload?.[0]?.payload as DailySentiment | undefined) : undefined
  if (!d) return null
  return (
    <div className="rounded-lg border border-slate-200 bg-white p-2 text-xs shadow-lg">
      <p className="font-semibold text-slate-800">{formatDayKey(d.date)}</p>
      <p className="tabular-nums">
        Sentiment score: <b>{d.avg_sentiment_score === null ? 'not scored' : d.avg_sentiment_score.toFixed(1)}</b>
      </p>
      <p className="text-slate-500">{d.article_count} article(s)</p>
    </div>
  )
}

/** Daily news sentiment (-100..+100). It describes coverage tone, not price moves. */
export function SentimentChart({ daily, height = 220 }: { daily: DailySentiment[]; height?: number }) {
  const data = daily.map((d) => ({ ...d, score: d.avg_sentiment_score ?? 0 }))
  return (
    <div style={{ height }} className="w-full" role="img" aria-label="Daily news sentiment chart">
      <ResponsiveContainer>
        <BarChart data={data} margin={{ top: 8, right: 8, bottom: 0, left: -12 }}>
          <CartesianGrid stroke={GRID} strokeDasharray="3 3" vertical={false} />
          <XAxis dataKey="date" tick={AXIS} tickFormatter={formatDayKey} minTickGap={24} tickLine={false} axisLine={{ stroke: GRID }} />
          <YAxis domain={[-100, 100]} tick={AXIS} ticks={[-100, -50, 0, 50, 100]} tickLine={false} axisLine={false} width={40} />
          <ReferenceLine y={0} stroke="#94a3b8" />
          <Tooltip content={SentimentTooltip} cursor={{ fill: '#f1f5f9' }} />
          <Bar dataKey="score" radius={[3, 3, 0, 0]} isAnimationActive={false}>
            {data.map((d) => (
              <Cell
                key={d.date}
                fill={d.avg_sentiment_score === null ? '#e2e8f0' : d.avg_sentiment_score >= 0 ? SENTIMENT_COLOR.Positive : SENTIMENT_COLOR.Negative}
              />
            ))}
          </Bar>
        </BarChart>
      </ResponsiveContainer>
    </div>
  )
}

// --- generic horizontal bars (backtest) -------------------------------------------------------

export interface GroupBar {
  name: string
  value: number
  n: number
  reliable: boolean
}

function GroupTooltip({ active, payload, unit }: TipProps & { unit: string }) {
  const d = active ? (payload?.[0]?.payload as GroupBar | undefined) : undefined
  if (!d) return null
  return (
    <div className="rounded-lg border border-slate-200 bg-white p-2 text-xs shadow-lg">
      <p className="font-semibold text-slate-800">{d.name}</p>
      <p className="tabular-nums">
        {d.value.toFixed(2)}
        {unit}
      </p>
      <p className="text-slate-500">{d.n} observations{d.reliable ? '' : ' · too few to trust'}</p>
    </div>
  )
}

/** Bars for one number per group. Groups with too little data are drawn faded. */
export function GroupBarChart({ data, unit = '%', height }: { data: GroupBar[]; unit?: string; height?: number }) {
  const h = height ?? Math.max(160, data.length * 30 + 40)
  return (
    <div style={{ height: h }} className="w-full" role="img" aria-label="Comparison chart">
      <ResponsiveContainer>
        <BarChart data={data} layout="vertical" margin={{ top: 4, right: 16, bottom: 0, left: 8 }}>
          <CartesianGrid stroke={GRID} strokeDasharray="3 3" horizontal={false} />
          <XAxis type="number" tick={AXIS} tickFormatter={(v: number) => `${v}${unit}`} tickLine={false} axisLine={{ stroke: GRID }} />
          <YAxis type="category" dataKey="name" tick={AXIS} width={150} tickLine={false} axisLine={false} />
          <ReferenceLine x={0} stroke="#94a3b8" />
          <Tooltip content={(p) => <GroupTooltip {...(p as TipProps)} unit={unit} />} cursor={{ fill: '#f1f5f9' }} />
          <Bar dataKey="value" radius={3} isAnimationActive={false}>
            {data.map((d) => (
              <Cell key={d.name} fill={d.value >= 0 ? '#10b981' : '#ef4444'} fillOpacity={d.reliable ? 1 : 0.35} />
            ))}
          </Bar>
        </BarChart>
      </ResponsiveContainer>
    </div>
  )
}

/** Share of articles by label as one stacked bar (pure CSS). */
export function LabelBar({ counts }: { counts: Record<string, number> }) {
  const total = Object.values(counts).reduce((a, b) => a + b, 0)
  if (total === 0) return null
  const parts: [string, string][] = [
    ['Positive', SENTIMENT_COLOR.Positive],
    ['Neutral', SENTIMENT_COLOR.Neutral],
    ['Negative', SENTIMENT_COLOR.Negative],
  ]
  return (
    <div>
      <div className="flex h-2.5 overflow-hidden rounded-full bg-slate-100" role="img" aria-label="Share of positive, neutral and negative articles">
        {parts.map(([name, color]) => (
          <span key={name} style={{ width: `${((counts[name] ?? 0) / total) * 100}%`, background: color }} title={`${name}: ${counts[name] ?? 0}`} />
        ))}
      </div>
      <p className="mt-1 flex gap-3 text-xs text-slate-600">
        {parts.map(([name, color]) => (
          <span key={name} className="inline-flex items-center gap-1">
            <span className="h-2 w-2 rounded-full" style={{ background: color }} />
            {name} {counts[name] ?? 0}
          </span>
        ))}
      </p>
    </div>
  )
}
