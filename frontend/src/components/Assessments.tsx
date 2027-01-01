import { Link } from 'react-router-dom'

import type { Assessment, AssessmentItem } from '@/api/types'
import { fmtRatio, formatDateTime } from '@/lib/format'

import { Chip, DirectionBadge, EstimateTag, ImpactBadge } from './badges'

/** Impact estimates as a list of readable rows (each row is one article's estimated effect). */
export function AssessmentList({ items }: { items: AssessmentItem[] }) {
  return (
    <ul className="divide-y divide-slate-100">
      {items.map((a, i) => (
        <li key={`${a.article_id}-${a.ticker ?? a.sector}-${i}`} className="py-3 first:pt-0 last:pb-0">
          <div className="flex flex-wrap items-center gap-2">
            <DirectionBadge direction={a.direction} />
            <ImpactBadge level={a.impact} />
            <EstimateTag />
            {a.event_type && <Chip>{a.event_type}</Chip>}
            <span className="text-xs text-slate-500">
              {a.time_horizon} · confidence {fmtRatio(a.confidence)} · {a.relation === 'direct' ? 'named in the news' : 'via sector'}
            </span>
          </div>
          <p className="mt-1.5 text-sm font-medium text-slate-900">
            <Link to={`/news/${a.article_id}`} className="hover:text-brand-700 hover:underline">
              {a.headline}
            </Link>
          </p>
          <p className="mt-0.5 text-sm text-slate-600">{a.reasoning}</p>
          <p className="mt-0.5 text-xs text-slate-400">
            {a.source} · {formatDateTime(a.published_at)}
            {a.sentiment && <> · news tone: {a.sentiment}</>}
          </p>
        </li>
      ))}
    </ul>
  )
}

/** The per-stock / per-sector rows inside one article's impact analysis. */
export function AssessmentTable({ rows }: { rows: Assessment[] }) {
  return (
    <div className="overflow-x-auto">
      <table className="min-w-full divide-y divide-slate-100">
        <thead>
          <tr>
            <th className="th">Target</th>
            <th className="th">Direction</th>
            <th className="th">Impact</th>
            <th className="th">Confidence</th>
            <th className="th">Horizon</th>
            <th className="th">Why (estimate)</th>
          </tr>
        </thead>
        <tbody className="divide-y divide-slate-50">
          {rows.map((r, i) => (
            <tr key={`${r.ticker ?? r.sector}-${i}`}>
              <td className="td whitespace-nowrap">
                {r.target_type === 'stock' && r.ticker ? (
                  <Link to={`/stocks/${r.ticker}`} className="font-medium text-brand-700 hover:underline">
                    {r.ticker}
                  </Link>
                ) : (
                  <span className="font-medium text-slate-800">{r.sector}</span>
                )}
                <div className="text-xs text-slate-400">{r.target_type === 'stock' ? (r.relation === 'direct' ? 'named' : 'via sector') : 'sector'}</div>
              </td>
              <td className="td">
                <DirectionBadge direction={r.direction} />
              </td>
              <td className="td">
                <ImpactBadge level={r.impact} />
              </td>
              <td className="td tabular-nums">{fmtRatio(r.confidence)}</td>
              <td className="td whitespace-nowrap">{r.time_horizon}</td>
              <td className="td max-w-md text-slate-600">{r.reasoning}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  )
}
