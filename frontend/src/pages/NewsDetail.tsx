import { Link, useNavigate, useParams } from 'react-router-dom'

import { useArticle } from '@/api/queries'
import type { NewsArticleDetail, SentimentDetail } from '@/api/types'
import { AssessmentTable } from '@/components/Assessments'
import { Chip, EstimateTag, ImpactBadge, Pill, ProbabilityBars, ScoreBar, SentimentBadge } from '@/components/badges'
import { Async, Card, Notice, PageHeader } from '@/components/ui'
import { fmtNumber, fmtRatio, formatDateTime } from '@/lib/format'

interface FactorDetail {
  value: number | null
  weight: number
  available: boolean
}
interface Breakdown {
  polarity?: number
  model_confidence?: number
  reliability?: { value: number; factors: Record<string, FactorDetail> }
  impact?: { value: number; factors: Record<string, FactorDetail> }
  analysis_completeness?: number
  unavailable_factors?: string[]
  age_hours?: number
  formulas?: Record<string, string>
}

const FACTOR_LABEL: Record<string, string> = {
  sentiment_strength: 'Sentiment strength',
  source_credibility: 'Source credibility',
  recency: 'Recency',
  novelty: 'Novelty',
  coverage: 'Duplicate coverage',
  company_relevance: 'Company relevance',
  event_importance: 'Event importance',
  historical_reaction: 'Historical reaction',
}

function FactorTable({ title, factors, total }: { title: string; factors: Record<string, FactorDetail>; total?: number }) {
  return (
    <div>
      <h4 className="mb-1 text-xs font-semibold uppercase tracking-wide text-slate-500">
        {title}
        {total !== undefined && <span className="ml-2 font-normal normal-case text-slate-400">= {fmtNumber(total, 2)}</span>}
      </h4>
      <table className="min-w-full text-xs">
        <tbody>
          {Object.entries(factors).map(([key, f]) => (
            <tr key={key} className="border-t border-slate-100">
              <td className="py-1 pr-3 text-slate-600">{FACTOR_LABEL[key] ?? key}</td>
              <td className="py-1 pr-3 tabular-nums">{f.available && f.value !== null ? fmtNumber(f.value, 2) : <span className="text-slate-400">not available</span>}</td>
              <td className="py-1 text-right tabular-nums text-slate-400">{f.available ? `weight ${fmtRatio(f.weight)}` : ''}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  )
}

function SentimentPanel({ s }: { s: SentimentDetail }) {
  const b = (s.score_breakdown ?? null) as Breakdown | null
  return (
    <Card title="Sentiment" subtitle="How the wording reads: a model output, not a price view" actions={<EstimateTag>Model reading</EstimateTag>}>
      <div className="flex flex-wrap items-center gap-3">
        <SentimentBadge label={s.label} />
        <ScoreBar score={s.sentiment_score} />
      </div>
      <div className="mt-4">
        <ProbabilityBars probabilities={s.probabilities} />
      </div>
      <dl className="mt-4 grid grid-cols-3 gap-3 text-sm">
        <div>
          <dt className="text-xs text-slate-500">Model confidence</dt>
          <dd className="font-semibold tabular-nums">{fmtRatio(s.confidence)}</dd>
        </div>
        <div>
          <dt className="text-xs text-slate-500">Overall confidence</dt>
          <dd className="font-semibold tabular-nums">{s.confidence_score === null || s.confidence_score === undefined ? '–' : fmtRatio(s.confidence_score)}</dd>
        </div>
        <div>
          <dt className="text-xs text-slate-500">Prominence score</dt>
          <dd className="font-semibold tabular-nums">{s.impact_score === null || s.impact_score === undefined ? '–' : fmtNumber(s.impact_score, 0)}/100</dd>
        </div>
      </dl>
      {s.explanation && <p className="mt-3 text-sm text-slate-600">{s.explanation}</p>}
      <p className="mt-3 text-xs text-slate-400">
        {s.model_name} · {s.model_version.slice(0, 10)} · analysed {formatDateTime(s.analyzed_at)}
      </p>
      {b && (
        <details className="mt-3 rounded-lg border border-slate-200 bg-slate-50 p-3 text-sm">
          <summary className="cursor-pointer font-medium text-slate-700">How the score was built</summary>
          <div className="mt-3 space-y-4">
            {b.formulas && (
              <ul className="space-y-1 text-xs text-slate-500">
                {Object.entries(b.formulas).map(([k, v]) => (
                  <li key={k}>
                    <span className="font-medium text-slate-600">{k.replace('_', ' ')}:</span> {v}
                  </li>
                ))}
              </ul>
            )}
            {b.reliability && <FactorTable title="Reliability factors" factors={b.reliability.factors} total={b.reliability.value} />}
            {b.impact && <FactorTable title="Prominence factors" factors={b.impact.factors} total={b.impact.value} />}
            {b.unavailable_factors && b.unavailable_factors.length > 0 && (
              <p className="text-xs text-slate-500">
                Not available (left out, never guessed): {b.unavailable_factors.map((k) => FACTOR_LABEL[k] ?? k).join(', ')}.
              </p>
            )}
          </div>
        </details>
      )}
    </Card>
  )
}

function ImpactPanel({ article }: { article: NewsArticleDetail }) {
  const impact = article.impact
  if (!impact) {
    return (
      <Card title="Estimated market impact" actions={<EstimateTag />}>
        <p className="text-sm text-slate-500">
          No impact estimate for this article. It either has not been analysed yet, or no tracked stock or sector was affected.
        </p>
      </Card>
    )
  }
  return (
    <Card
      title="Estimated market impact"
      subtitle="A rule-based expectation of the effect, distinct from the news tone"
      actions={
        <span className="flex items-center gap-1.5">
          <EstimateTag>{impact.is_illustrative ? 'Illustrative estimate' : 'Model estimate'}</EstimateTag>
        </span>
      }
    >
      <div className="flex flex-wrap items-center gap-2">
        <ImpactBadge level={impact.impact_level} />
        {impact.event_type && <Chip>{impact.event_type}</Chip>}
        {impact.event_variant && <Chip>{impact.event_variant}</Chip>}
        {impact.time_horizon && <Chip>Horizon: {impact.time_horizon}</Chip>}
      </div>

      {impact.tone_note && <div className="mt-3"><Notice tone="warn" title="Tone and effect differ">{impact.tone_note}</Notice></div>}

      {impact.affected_sectors.length > 0 && (
        <p className="mt-3 text-sm text-slate-700">
          <span className="text-xs font-medium uppercase tracking-wide text-slate-500">Affected sectors </span>
          {impact.affected_sectors.join(', ')}
        </p>
      )}

      {impact.assessments.length > 0 ? (
        <div className="mt-3">
          <AssessmentTable rows={impact.assessments} />
        </div>
      ) : (
        <p className="mt-3 text-sm text-slate-500">No stock or sector crossed the reporting threshold.</p>
      )}

      {impact.notes && impact.notes.length > 0 && (
        <ul className="mt-3 list-disc space-y-0.5 pl-5 text-xs text-slate-500">
          {impact.notes.map((n) => (
            <li key={n}>{n}</li>
          ))}
        </ul>
      )}
      {impact.tone_vs_impact && <p className="mt-3 text-xs text-slate-500">{impact.tone_vs_impact}</p>}
      {impact.disclaimer && <p className="mt-2 text-xs text-slate-400">{impact.disclaimer}</p>}
    </Card>
  )
}

function Detected({ article }: { article: NewsArticleDetail }) {
  const companies = article.companies ?? []
  const sectors = article.sectors ?? []
  if (companies.length === 0 && sectors.length === 0) return null
  return (
    <Card title="Detected companies and sectors" subtitle="Found by dictionary matching, context rules and models; low-relevance mentions are shown too">
      {companies.length > 0 && (
        <div className="overflow-x-auto">
          <table className="min-w-full">
            <thead>
              <tr>
                <th className="th">Company</th>
                <th className="th">Matched</th>
                <th className="th">How</th>
                <th className="th">Confidence</th>
                <th className="th">Relevance</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-50">
              {companies.map((c) => (
                <tr key={c.ticker}>
                  <td className="td">
                    <Link to={`/stocks/${c.ticker}`} className="font-medium text-brand-700 hover:underline">
                      {c.ticker}
                    </Link>
                    <div className="text-xs text-slate-400">{c.name}</div>
                  </td>
                  <td className="td text-slate-600">
                    “{c.matched_text}” {c.in_title && <Pill className="bg-slate-50 text-slate-500 ring-slate-200">in title</Pill>}
                  </td>
                  <td className="td text-slate-600">{c.match_type.replace('_', ' ')}</td>
                  <td className="td tabular-nums">{fmtRatio(c.confidence)}</td>
                  <td className="td tabular-nums">{fmtRatio(c.relevance)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      {sectors.length > 0 && (
        <div className={`flex flex-wrap gap-2 ${companies.length > 0 ? 'mt-3 border-t border-slate-100 pt-3' : ''}`}>
          {sectors.map((s) => (
            <Link key={s.slug} to={`/sectors/${s.slug}`} className="rounded-lg bg-slate-100 px-2 py-1 text-xs text-slate-700 hover:bg-slate-200">
              {s.name} <span className="text-slate-400">{fmtRatio(s.score)}</span>
            </Link>
          ))}
        </div>
      )}
    </Card>
  )
}

export default function NewsDetail() {
  const { id } = useParams()
  const navigate = useNavigate()
  const query = useArticle(Number(id))

  return (
    <>
      <button className="btn-ghost mb-2 -ml-2" onClick={() => (window.history.length > 1 ? navigate(-1) : navigate('/news'))}>
        ← Back
      </button>
      <Async query={query}>
        {(a) => (
          <div className="space-y-5">
            <PageHeader
              title={a.title}
              subtitle={
                <span className="flex flex-wrap items-center gap-x-2 gap-y-1">
                  <span className="font-medium text-slate-700">{a.publisher ?? a.source.name}</span>
                  <span aria-hidden>·</span>
                  <time dateTime={a.published_at}>{formatDateTime(a.published_at)}</time>
                  {a.published_at_precision === 'date' && <Pill className="bg-slate-50 text-slate-500 ring-slate-200">date only, no time of day</Pill>}
                  {a.is_sample && <Pill className="bg-fuchsia-100 text-fuchsia-900 ring-fuchsia-300">sample data</Pill>}
                </span>
              }
              actions={
                <a className="btn-secondary" href={a.url} target="_blank" rel="noopener noreferrer">
                  Read at source ↗
                </a>
              }
            />
            {a.duplicate_of_id && (
              <Notice tone="info">
                This is follow-on coverage of a story we already have.{' '}
                <Link className="font-medium underline" to={`/news/${a.duplicate_of_id}`}>
                  See the original article
                </Link>
                .
              </Notice>
            )}
            {(a.summary || a.content) && (
              <Card title="Summary" subtitle="Only the headline and summary are stored; the full article stays with the publisher">
                <p className="whitespace-pre-line text-sm leading-relaxed text-slate-700">{a.content ?? a.summary}</p>
              </Card>
            )}
            <div className="grid gap-5 lg:grid-cols-2">
              {a.sentiment ? (
                <SentimentPanel s={a.sentiment} />
              ) : (
                <Card title="Sentiment" actions={<EstimateTag />}>
                  <p className="text-sm text-slate-500">This article has not been analysed yet.</p>
                </Card>
              )}
              <ImpactPanel article={a} />
            </div>
            <Detected article={a} />
          </div>
        )}
      </Async>
    </>
  )
}
