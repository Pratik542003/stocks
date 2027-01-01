import { useState } from 'react'

import { useSectors, useStocks } from '@/api/queries'

/** Choose stocks (by ticker) and sectors; both appear as removable chips. */
export function TargetPicker({
  tickers,
  sectors,
  onChange,
}: {
  tickers: string[]
  sectors: string[]
  onChange: (next: { tickers: string[]; sectors: string[] }) => void
}) {
  const stocks = useStocks({ page: 1, page_size: 100 })
  const allSectors = useSectors()
  const [text, setText] = useState('')
  const [error, setError] = useState<string | null>(null)

  const known = new Map((stocks.data?.items ?? []).map((s) => [s.ticker, s.name]))

  const addTicker = () => {
    const wanted = text
      .split(/[\s,]+/)
      .map((t) => t.trim().toUpperCase())
      .filter(Boolean)
    if (wanted.length === 0) return
    const unknown = known.size > 0 ? wanted.filter((t) => !known.has(t)) : []
    if (unknown.length > 0) {
      setError(`Not in the tracked universe: ${unknown.join(', ')}`)
      return
    }
    setError(null)
    onChange({ tickers: [...new Set([...tickers, ...wanted])], sectors })
    setText('')
  }

  const sectorNames = new Map((allSectors.data ?? []).map((s) => [s.slug, s.name]))

  return (
    <div className="space-y-3">
      <div>
        <span className="label">Stocks</span>
        <div className="flex gap-2">
          <input
            className="input"
            list="tracked-tickers"
            value={text}
            placeholder="Ticker, e.g. TCS (several: TCS, INFY)"
            onChange={(e) => setText(e.target.value)}
            onKeyDown={(e) => {
              if (e.key === 'Enter') {
                e.preventDefault()
                addTicker()
              }
            }}
          />
          <datalist id="tracked-tickers">
            {[...known.entries()].map(([t, name]) => (
              <option key={t} value={t}>
                {name}
              </option>
            ))}
          </datalist>
          <button type="button" className="btn-secondary" onClick={addTicker}>
            Add
          </button>
        </div>
        {error && <p className="mt-1 text-xs text-red-600">{error}</p>}
      </div>
      <label className="block">
        <span className="label">Sectors</span>
        <select
          className="input"
          value=""
          onChange={(e) => {
            const slug = e.target.value
            if (slug && !sectors.includes(slug)) onChange({ tickers, sectors: [...sectors, slug] })
          }}
        >
          <option value="">Add a sector…</option>
          {allSectors.data
            ?.filter((s) => !sectors.includes(s.slug))
            .map((s) => (
              <option key={s.slug} value={s.slug}>
                {s.name}
              </option>
            ))}
        </select>
      </label>
      {(tickers.length > 0 || sectors.length > 0) && (
        <ul className="flex flex-wrap gap-1.5">
          {tickers.map((t) => (
            <li key={`t-${t}`} className="inline-flex items-center gap-1 rounded-full bg-brand-50 px-2 py-0.5 text-xs font-medium text-brand-700">
              {t}
              <button type="button" aria-label={`Remove ${t}`} className="opacity-60 hover:opacity-100" onClick={() => onChange({ tickers: tickers.filter((x) => x !== t), sectors })}>
                ×
              </button>
            </li>
          ))}
          {sectors.map((s) => (
            <li key={`s-${s}`} className="inline-flex items-center gap-1 rounded-full bg-slate-100 px-2 py-0.5 text-xs text-slate-700">
              {sectorNames.get(s) ?? s}
              <button type="button" aria-label={`Remove ${s}`} className="opacity-60 hover:opacity-100" onClick={() => onChange({ tickers, sectors: sectors.filter((x) => x !== s) })}>
                ×
              </button>
            </li>
          ))}
        </ul>
      )}
    </div>
  )
}
