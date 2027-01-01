const IST = 'Asia/Kolkata'

const dateTime = new Intl.DateTimeFormat('en-IN', {
  timeZone: IST,
  day: '2-digit',
  month: 'short',
  year: 'numeric',
  hour: 'numeric',
  minute: '2-digit',
  hour12: true,
})
const dateOnly = new Intl.DateTimeFormat('en-IN', { timeZone: IST, day: '2-digit', month: 'short', year: 'numeric' })
const timeOnly = new Intl.DateTimeFormat('en-IN', { timeZone: IST, hour: 'numeric', minute: '2-digit', hour12: true })
const shortDay = new Intl.DateTimeFormat('en-IN', { timeZone: IST, day: '2-digit', month: 'short' })
const isoDayKey = new Intl.DateTimeFormat('en-CA', { timeZone: IST, year: 'numeric', month: '2-digit', day: '2-digit' })

const parse = (value: string | null | undefined): Date | null => {
  if (!value) return null
  const d = new Date(value)
  return Number.isNaN(d.getTime()) ? null : d
}

/** All timestamps arrive as UTC ISO strings; they are always shown in IST. */
export const formatDateTime = (value: string | null | undefined): string => {
  const d = parse(value)
  return d ? `${dateTime.format(d)} IST` : '–'
}

export const formatDate = (value: string | null | undefined): string => {
  const d = parse(value)
  return d ? dateOnly.format(d) : '–'
}

export const formatTime = (value: string | null | undefined): string => {
  const d = parse(value)
  return d ? `${timeOnly.format(d)} IST` : '–'
}

/** "2026-12-31" (an IST calendar date from the API) to "31 Dec". */
export const formatDayKey = (day: string): string => {
  const d = new Date(`${day}T12:00:00+05:30`)
  return Number.isNaN(d.getTime()) ? day : shortDay.format(d)
}

/** The IST calendar date of a UTC timestamp, as `YYYY-MM-DD`. */
export const istDay = (value: string): string => {
  const d = parse(value)
  return d ? isoDayKey.format(d) : ''
}

export const timeAgo = (value: string | null | undefined, now: number = Date.now()): string => {
  const d = parse(value)
  if (!d) return '–'
  const seconds = Math.round((now - d.getTime()) / 1000)
  if (seconds < 45) return 'just now'
  const minutes = Math.round(seconds / 60)
  if (minutes < 60) return `${minutes}m ago`
  const hours = Math.round(minutes / 60)
  if (hours < 24) return `${hours}h ago`
  const days = Math.round(hours / 24)
  if (days < 30) return `${days}d ago`
  return formatDate(value)
}

export const fmtNumber = (value: number | null | undefined, digits = 2): string =>
  value === null || value === undefined || Number.isNaN(value)
    ? '–'
    : value.toLocaleString('en-IN', { minimumFractionDigits: digits, maximumFractionDigits: digits })

export const fmtPrice = (value: number | null | undefined): string => fmtNumber(value, 2)

export const fmtPct = (value: number | null | undefined, digits = 2, withSign = true): string => {
  if (value === null || value === undefined || Number.isNaN(value)) return '–'
  const sign = withSign && value > 0 ? '+' : ''
  return `${sign}${value.toFixed(digits)}%`
}

export const fmtSigned = (value: number | null | undefined, digits = 2): string => {
  if (value === null || value === undefined || Number.isNaN(value)) return '–'
  return `${value > 0 ? '+' : ''}${value.toFixed(digits)}`
}

export const fmtCompact = (value: number | null | undefined): string =>
  value === null || value === undefined
    ? '–'
    : new Intl.NumberFormat('en-IN', { notation: 'compact', maximumFractionDigits: 1 }).format(value)

export const fmtRatio = (value: number | null | undefined, digits = 0): string =>
  value === null || value === undefined ? '–' : `${(value * 100).toFixed(digits)}%`

/** Text colour for a price change or an abnormal return. */
export const changeClass = (value: number | null | undefined): string =>
  value === null || value === undefined || value === 0 ? 'text-slate-600' : value > 0 ? 'text-emerald-600' : 'text-red-600'

/** Text colour for a -100..+100 sentiment score. */
export const scoreClass = (score: number | null | undefined): string =>
  score === null || score === undefined
    ? 'text-slate-500'
    : score >= 15
      ? 'text-emerald-600'
      : score <= -15
        ? 'text-red-600'
        : 'text-slate-600'

export const plural = (n: number, word: string): string => `${n.toLocaleString('en-IN')} ${word}${n === 1 ? '' : 's'}`
