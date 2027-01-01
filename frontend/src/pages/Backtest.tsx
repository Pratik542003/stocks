import { useMemo, useState } from 'react'
import { Link } from 'react-router-dom'

import { errorMessage } from '@/api/client'
import { useBacktestResults, useBacktestRuns, useRunBacktest } from '@/api/queries'
import type { BacktestExample, BacktestMetrics, BacktestRow, BacktestRunRequest, BacktestSummary, ImpactLevel } from '@/api/types'
import { Chip, Pill } from '@/components/badges'
import { GroupBarChart, type GroupBar } from '@/components/charts'
import { useToast } from '@/components/toast-context'
import { Async, Card, EmptyState, Field, Notice, PageHeader, Segmented, Spinner, Tabs } from '@/components/ui'
import { IMPACT_LEVELS } from '@/lib/constants'
import { changeClass, fmtPct, fmtRatio, formatDateTime } from '@/lib/format'

type GroupType = BacktestRow['group_type']

const GROUPS: { value: GroupType; label: string; help: string }[] = [
  { value: 'overall', label: 'Overall', help: 'Everything together.' },
  { value: 'event_type', label: 'By event type', help: 'Does the estimate work better for some kinds of news (rate decisions, crude, results…)?' },
  { value: 'direction', label: 'By expected direction', help: 'Bullish versus Bearish calls. Neutral and Mixed calls are never scored.' },
  { value: 'impact_level', label: 'By impact level', help: 'Do higher estimated impacts really move prices more?' },
  { value: 'sentiment', label: 'By news tone', help: 'Tests the wording itself: Positive should mean “up”. It usually does not, which is why tone is not used as the impact.' },
  { value: 'relation', label: 'Named vs via sector', help: 'Stocks named in the news versus stocks reached through their sector.' },
  { value: 'entry_basis', label: 'By entry timing', help: 'How the starting price was chosen, given when the news arrived.' },
]

const ENTRY_HELP: Record<string, string> = {
  next_open: 'News arrived while the market was closed: measured from the next opening price.',
  intraday: 'News arrived in-session and intraday bars exist: measured from the first bar after publication.',
  session_close: 'News arrived in-session, daily bars only: measured from that day’s close (the news-day move is not counted).',
}

function accuracyCell(row: BacktestRow, m: BacktestMetrics) {
  if (row.directional_accuracy === null || row.directional_accuracy === undefined) return <span className="text-slate-400">not scored</span>
  const ci = m.accuracy_ci95
  const chance = ci ? ci[0] <= 0.5 && ci[1] >= 0.5 : false
  return (
    <div>
      <span className="font-semibold tabular-nums">{fmtRatio(row.directional_accuracy)}</span>
      {ci && (
        <span className="ml-1 text-xs text-slate-500 tabular-nums">
          [{fmtRatio(ci[0])}–{fmtRatio(ci[1])}]
        </span>
      )}
      <div className="text-xs text-slate-400">
        {m.accuracy_p_value !== null && m.accuracy_p_value !== undefined && <>p = {m.accuracy_p_value.toFixed(2)} · </>}
        {chance ? <span title="The 95% range includes 50%, the hit rate of a coin flip">consistent with chance</span> : 'differs from chance'}
      </div>
    </div>
  )
}

function ResultsTable({ rows, groupType }: { rows: BacktestRow[]; groupType: GroupType }) {
  if (rows.length === 0) return <EmptyState title="No rows for this selection" hint="That horizon had no measurable observations (prices not yet available, or no intraday data)." />
  return (
    <div className="overflow-x-auto">
      <table className="min-w-full divide-y divide-slate-100">
        <thead className="bg-slate-50">
          <tr>
            <th className="th">Group</th>
            <th className="th text-right">Observations</th>
            <th className="th text-right">News days</th>
            <th className="th text-right">Avg return</th>
            <th className="th text-right">Benchmark</th>
            <th className="th text-right">Abnormal</th>
            <th className="th">Direction accuracy</th>
            <th className="th text-right">False positives</th>
            <th className="th">Reliability</th>
          </tr>
        </thead>
        <tbody className="divide-y divide-slate-50">
          {rows.map((r) => {
            const m = r.metrics as BacktestMetrics
            const weak = m.reliability !== 'sufficient'
            return (
              <tr key={`${r.group_type}-${r.group_value}`} className={weak ? 'bg-slate-50/50 text-slate-500' : ''}>
                <td className="td font-medium text-slate-800" title={groupType === 'entry_basis' ? ENTRY_HELP[r.group_value ?? ''] : undefined}>
                  {r.group_value === 'all' ? 'All observations' : r.group_value}
                </td>
                <td className="td text-right tabular-nums">{r.sample_size}</td>
                <td className="td text-right tabular-nums">{m.news_days ?? '–'}</td>
                <td className={`td text-right tabular-nums ${changeClass(r.avg_return)}`}>{fmtPct(r.avg_return)}</td>
                <td className="td text-right tabular-nums">{fmtPct(r.avg_benchmark_return)}</td>
                <td className={`td text-right font-medium tabular-nums ${changeClass(r.avg_abnormal_return)}`}>{fmtPct(r.avg_abnormal_return)}</td>
                <td className="td">{accuracyCell(r, m)}</td>
                <td className="td text-right tabular-nums">
                  {r.false_positive_rate === null || r.false_positive_rate === undefined ? (
                    <span className="text-slate-400">–</span>
                  ) : (
                    <>
                      {fmtRatio(r.false_positive_rate)}
                      <div className="text-xs text-slate-400" title="The rate you would get if the direction were a coin flip">
                        chance {fmtRatio(m.chance_false_positive_rate)}
                      </div>
                    </>
                  )}
                </td>
                <td className="td">
                  {weak ? (
                    <Pill className="bg-amber-50 text-amber-800 ring-amber-200" title={`Fewer than ${m.min_sample ?? 30} distinct news days`}>
                      insufficient
                    </Pill>
                  ) : (
                    <Pill className="bg-emerald-50 text-emerald-800 ring-emerald-200">sufficient</Pill>
                  )}
                </td>
              </tr>
            )
          })}
        </tbody>
      </table>
    </div>
  )
}

function Examples({ examples }: { examples: NonNullable<BacktestSummary['examples']> }) {
  const card = (e: BacktestExample, i: number) => (
    <li key={`${e.headline}-${e.target}-${i}`} className="rounded-lg border border-slate-200 p-2.5 text-sm">
      <p className="font-medium text-slate-800">{e.headline}</p>
      <p className="mt-0.5 text-xs text-slate-500">
        {e.target} · predicted {e.predicted} ({e.impact} impact) · entry {e.entry.replace('_', ' ')}
      </p>
      <p className="mt-1 text-xs tabular-nums">
        stock {fmtPct(e.return_pct)} · benchmark {fmtPct(e.benchmark_pct)} · <b className={changeClass(e.abnormal_pct)}>abnormal {fmtPct(e.abnormal_pct)}</b>
      </p>
    </li>
  )
  if (examples.hits.length === 0 && examples.misses.length === 0) return null
  return (
    <Card title="Worked examples" subtitle={`Largest abnormal moves at the ${examples.horizon ?? ''} horizon: read a few to sanity-check the arithmetic`}>
      <div className="grid gap-4 md:grid-cols-2">
        <div>
          <h3 className="mb-2 text-xs font-semibold uppercase tracking-wide text-emerald-700">Expected direction matched</h3>
          <ul className="space-y-2">{examples.hits.map(card)}</ul>
        </div>
        <div>
          <h3 className="mb-2 text-xs font-semibold uppercase tracking-wide text-red-700">Expected direction missed</h3>
          <ul className="space-y-2">{examples.misses.map(card)}</ul>
        </div>
      </div>
    </Card>
  )
}

function SummaryCard({ s }: { s: BacktestSummary }) {
  const horizons = Object.keys(s.observations ?? {})
  return (
    <Card title="What was measured">
      <dl className="grid grid-cols-2 gap-4 text-sm sm:grid-cols-4">
        <div>
          <dt className="text-xs text-slate-500">Articles / estimates</dt>
          <dd className="font-semibold tabular-nums">
            {s.articles ?? '–'} / {s.assessments ?? '–'}
          </dd>
        </div>
        <div>
          <dt className="text-xs text-slate-500">Target · benchmark</dt>
          <dd className="font-semibold">
            {s.target} · {s.benchmark}
          </dd>
        </div>
        <div>
          <dt className="text-xs text-slate-500">Prices</dt>
          <dd className="font-semibold">{s.provider}</dd>
        </div>
        <div>
          <dt className="text-xs text-slate-500">Reaction base</dt>
          <dd className="font-semibold">{s.reaction_base === 'previous_close' ? 'previous close (includes gap)' : 'next open (tradeable)'}</dd>
        </div>
      </dl>
      {horizons.length > 0 && (
        <div className="mt-4 overflow-x-auto">
          <table className="min-w-full text-xs">
            <thead>
              <tr className="text-left text-slate-500">
                <th className="py-1 pr-4 font-medium">Horizon</th>
                <th className="py-1 pr-4 font-medium">Measured</th>
                <th className="py-1 font-medium">Skipped (and why)</th>
              </tr>
            </thead>
            <tbody>
              {horizons.map((h) => {
                const skipped = Object.entries(s.skipped?.[h] ?? {})
                return (
                  <tr key={h} className="border-t border-slate-100">
                    <td className="py-1 pr-4 font-medium text-slate-700">{h}</td>
                    <td className="py-1 pr-4 tabular-nums">{s.observations?.[h]}</td>
                    <td className="py-1 text-slate-500">
                      {skipped.length === 0
                        ? '–'
                        : skipped.map(([reason, n]) => `${n} ${reason.replaceAll('_', ' ')}`).join(', ')}
                    </td>
                  </tr>
                )
              })}
            </tbody>
          </table>
        </div>
      )}
      {s.data_range && (
        <p className="mt-3 text-xs text-slate-400">
          Benchmark prices cover {s.data_range.benchmark_first} to {s.data_range.benchmark_last}. Windows whose prices do not exist yet are skipped, never estimated.
        </p>
      )}
    </Card>
  )
}

const ALL_HORIZONS = ['15m', '1h', '1d', '3d', '5d', '20d'] as const

function RunForm({ onStarted }: { onStarted: (id: string) => void }) {
  const run = useRunBacktest()
  const toast = useToast()
  const [horizons, setHorizons] = useState<string[]>(['1d', '3d', '5d'])
  const [benchmark, setBenchmark] = useState<BacktestRunRequest['benchmark']>('NIFTY50')
  const [target, setTarget] = useState<BacktestRunRequest['target']>('stock')
  const [reactionBase, setReactionBase] = useState<BacktestRunRequest['reaction_base']>('open')
  const [relation, setRelation] = useState('')
  const [minSample, setMinSample] = useState(30)
  const [latency, setLatency] = useState(0)
  const [flagLevel, setFlagLevel] = useState<ImpactLevel>('Moderate')
  const [includeSample, setIncludeSample] = useState(false)
  const [allowSynthetic, setAllowSynthetic] = useState(false)

  const toggle = (h: string) => setHorizons((cur) => (cur.includes(h) ? cur.filter((x) => x !== h) : [...cur, h]))

  const submit = async () => {
    try {
      const result = await run.mutateAsync({
        horizons: horizons as BacktestRunRequest['horizons'],
        benchmark,
        target,
        reaction_base: reactionBase,
        relation: relation ? (relation as 'direct' | 'sector') : null,
        min_sample: minSample,
        latency_minutes: latency,
        flag_min_level: flagLevel,
        include_sample: includeSample,
        allow_synthetic: allowSynthetic,
      })
      toast({ kind: 'success', title: 'Backtest started', body: 'Results appear below when it finishes.' })
      onStarted(result.id)
    } catch (error) {
      toast({ kind: 'error', title: 'Could not start the backtest', body: errorMessage(error) })
    }
  }

  return (
    <details className="card card-pad">
      <summary className="cursor-pointer text-sm font-semibold text-slate-800">Run a new validation (administrators)</summary>
      <div className="mt-4 space-y-4">
        <fieldset>
          <legend className="label">Horizons</legend>
          <div className="flex flex-wrap gap-3">
            {ALL_HORIZONS.map((h) => (
              <label key={h} className="flex items-center gap-1.5 text-sm">
                <input type="checkbox" checked={horizons.includes(h)} onChange={() => toggle(h)} />
                {h}
              </label>
            ))}
          </div>
          <p className="mt-1 text-xs text-slate-500">15m and 1h need stored intraday bars (about the last 60 days). Day horizons are trading sessions.</p>
        </fieldset>
        <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
          <Field label="Benchmark">
            <select className="input" value={benchmark} onChange={(e) => setBenchmark(e.target.value as BacktestRunRequest['benchmark'])}>
              <option>NIFTY50</option>
              <option>SENSEX</option>
              <option>BANKNIFTY</option>
            </select>
          </Field>
          <Field label="Validate">
            <select className="input" value={target} onChange={(e) => setTarget(e.target.value as BacktestRunRequest['target'])}>
              <option value="stock">Stock estimates</option>
              <option value="sector">Sector estimates (vs sector index)</option>
            </select>
          </Field>
          <Field label="Estimates">
            <select className="input" value={relation} onChange={(e) => setRelation(e.target.value)}>
              <option value="">All</option>
              <option value="direct">Named in the news</option>
              <option value="sector">Via sector</option>
            </select>
          </Field>
          <Field label="Reaction measured from" hint="Open is what could actually be traded.">
            <select className="input" value={reactionBase} onChange={(e) => setReactionBase(e.target.value as BacktestRunRequest['reaction_base'])}>
              <option value="open">Next open (tradeable)</option>
              <option value="previous_close">Previous close (with gap)</option>
            </select>
          </Field>
          <Field label="Flag calls at or above">
            <select className="input" value={flagLevel} onChange={(e) => setFlagLevel(e.target.value as ImpactLevel)}>
              {IMPACT_LEVELS.slice(0, 4).map((l) => (
                <option key={l}>{l}</option>
              ))}
            </select>
          </Field>
          <Field label="News days for “sufficient”">
            <input className="input" type="number" min={1} value={minSample} onChange={(e) => setMinSample(Math.max(1, Number(e.target.value) || 1))} />
          </Field>
          <Field label="Latency (minutes)" hint="Delay before you could act.">
            <input className="input" type="number" min={0} max={1440} value={latency} onChange={(e) => setLatency(Math.max(0, Number(e.target.value) || 0))} />
          </Field>
        </div>
        <div className="flex flex-wrap gap-x-6 gap-y-2 text-sm">
          <label className="flex items-center gap-2">
            <input type="checkbox" checked={includeSample} onChange={(e) => setIncludeSample(e.target.checked)} /> Include sample fixture news
          </label>
          <label className="flex items-center gap-2">
            <input type="checkbox" checked={allowSynthetic} onChange={(e) => setAllowSynthetic(e.target.checked)} /> Allow synthetic prices (pipeline testing only)
          </label>
        </div>
        <div className="flex items-center gap-3">
          <button className="btn-primary" disabled={run.isPending || horizons.length === 0} onClick={() => void submit()}>
            {run.isPending ? 'Starting…' : 'Run validation'}
          </button>
          <span className="text-xs text-slate-500">Requires an administrator account. Runs in the background.</span>
        </div>
      </div>
    </details>
  )
}

export default function Backtest() {
  const runs = useBacktestRuns()
  const [runId, setRunId] = useState<string | undefined>(undefined)
  const results = useBacktestResults(runId)
  const [horizon, setHorizon] = useState<string | null>(null)
  const [group, setGroup] = useState<GroupType>('overall')

  const all = useMemo(() => results.data?.results ?? [], [results.data])
  const horizons = useMemo(() => [...new Set(all.map((r) => r.horizon))], [all])
  const activeHorizon = horizon && horizons.includes(horizon) ? horizon : (horizons.includes('1d') ? '1d' : horizons[0])
  const rows = all
    .filter((r) => r.horizon === activeHorizon && r.group_type === group)
    .sort((a, b) => b.sample_size - a.sample_size)
  const chart: GroupBar[] = rows
    .filter((r) => r.avg_abnormal_return !== null && r.avg_abnormal_return !== undefined)
    .map((r) => ({
      name: r.group_value === 'all' ? 'All' : (r.group_value ?? ''),
      value: r.avg_abnormal_return as number,
      n: r.sample_size,
      reliable: (r.metrics as BacktestMetrics).reliability === 'sufficient',
    }))

  const run = results.data?.run
  const summary = (run?.summary ?? {}) as BacktestSummary
  const groupInfo = GROUPS.find((g) => g.value === group)

  return (
    <>
      <PageHeader
        title="Historical validation"
        subtitle="After each article was published, how did the stock actually move, compared with the market, and did the estimated direction match? This measures association, not cause."
      />

      <div className="space-y-5">
        <Notice tone="warn" title="Read before trusting any number">
          Other news, market-wide moves and noise all affect prices, so a match does not prove the news caused it. The estimation rules were written by hand, not fitted to these prices. Rows marked
          “insufficient” rest on too few news days to mean anything.
        </Notice>

        <RunForm onStarted={(id) => setRunId(id)} />

        <div className="flex flex-wrap items-end gap-3">
          <label className="min-w-64">
            <span className="label">Run</span>
            <select className="input" value={runId ?? ''} onChange={(e) => setRunId(e.target.value || undefined)}>
              <option value="">Latest completed run</option>
              {runs.data?.map((r) => (
                <option key={r.id} value={r.id}>
                  {formatDateTime(r.created_at)} · {r.status}
                </option>
              ))}
            </select>
          </label>
          {run && (
            <Pill className={run.status === 'completed' ? 'bg-emerald-50 text-emerald-800 ring-emerald-200' : run.status === 'failed' ? 'bg-red-50 text-red-800 ring-red-200' : 'bg-sky-50 text-sky-800 ring-sky-200'}>
              {run.status}
            </Pill>
          )}
        </div>

        <Async query={results}>
          {(data) => {
            if (!data.run) {
              return (
                <EmptyState
                  title="No validation has run yet"
                  hint={
                    <>
                      It needs stored impact estimates (<code className="rounded bg-slate-100 px-1">scripts.assess_impact</code>) and prices (<code className="rounded bg-slate-100 px-1">scripts.fetch_prices</code>). Then run one above, or use{' '}
                      <code className="rounded bg-slate-100 px-1">python -m scripts.run_backtest</code>.
                    </>
                  }
                />
              )
            }
            if (data.run.status === 'pending' || data.run.status === 'running') return <Spinner label="The backtest is running…" />
            if (data.run.status === 'failed') return <Notice tone="error" title="The run failed">{data.run.error_message}</Notice>
            return (
              <div className="space-y-5">
                {summary.is_synthetic && <Notice tone="warn" title="Synthetic prices">This run used generated demo prices, so the results mean nothing.</Notice>}
                {summary.note && <Notice tone="info">{summary.note}</Notice>}
                <SummaryCard s={summary} />

                {horizons.length > 0 && (
                  <Card
                    title="Results"
                    actions={<Segmented label="Horizon" value={activeHorizon ?? ''} onChange={setHorizon} options={horizons.map((h) => ({ value: h, label: h }))} />}
                  >
                    <Tabs value={group} onChange={setGroup} tabs={GROUPS.map((g) => ({ value: g.value, label: g.label }))} />
                    {groupInfo && <p className="mb-3 text-sm text-slate-500">{groupInfo.help}</p>}
                    <ResultsTable rows={rows} groupType={group} />
                    {group !== 'overall' && chart.length > 1 && (
                      <div className="mt-5 border-t border-slate-100 pt-4">
                        <h3 className="mb-1 text-sm font-semibold text-slate-700">Average abnormal return by group (faded = too few news days)</h3>
                        <GroupBarChart data={chart} />
                      </div>
                    )}
                  </Card>
                )}

                {summary.examples && <Examples examples={summary.examples} />}

                <Card title="How to read this" padded>
                  <dl className="space-y-2 text-sm text-slate-600">
                    <div>
                      <dt className="inline font-medium text-slate-800">Abnormal return </dt>
                      <dd className="inline">is the stock’s return minus the benchmark’s over the same window: what it did beyond the market.</dd>
                    </div>
                    <div>
                      <dt className="inline font-medium text-slate-800">Direction accuracy </dt>
                      <dd className="inline">
                        is the share of news days on which Bullish/Bearish matched the sign of the abnormal return. 50% is a coin flip; the bracketed range is the 95% interval, and “consistent with chance” means it includes 50%.
                      </dd>
                    </div>
                    <div>
                      <dt className="inline font-medium text-slate-800">False positives </dt>
                      <dd className="inline">
                        count flagged calls with no meaningful move in the predicted direction. Compare with the “chance” figure underneath: only a rate clearly below it means the calls carry information.
                      </dd>
                    </div>
                    <div>
                      <dt className="inline font-medium text-slate-800">News days </dt>
                      <dd className="inline">are the unit of evidence: stocks reacting to the same story or market day are one observation, not many.</dd>
                    </div>
                  </dl>
                </Card>

                <p className="text-xs text-slate-400">
                  {data.run.disclaimer} <Link to="/events" className="underline">Event types</Link> ·{' '}
                  <Chip>{data.run.id.slice(0, 8)}</Chip>
                </p>
                <ul className="list-disc space-y-0.5 pl-5 text-xs text-slate-500">
                  {data.notes.map((n) => (
                    <li key={n}>{n}</li>
                  ))}
                </ul>
              </div>
            )
          }}
        </Async>
      </div>
    </>
  )
}
