import { useState, type ReactNode } from 'react'
import { Link, NavLink, Outlet, useNavigate } from 'react-router-dom'

import { useHealth, useMarketStatus, useUnreadCount } from '@/api/queries'
import { useAuth } from '@/auth/context'
import { DISCLAIMER } from '@/lib/constants'
import { formatTime } from '@/lib/format'
import { useLive } from '@/realtime/context'

import { MarketStateBadge } from './badges'

const NAV: { to: string; label: string; icon: string; auth?: boolean }[] = [
  { to: '/', label: 'Dashboard', icon: '◧' },
  { to: '/news', label: 'News', icon: '☰' },
  { to: '/stocks', label: 'Stocks', icon: '↗' },
  { to: '/sectors', label: 'Sectors', icon: '▦' },
  { to: '/events', label: 'Events', icon: '⚑' },
  { to: '/backtest', label: 'Validation', icon: '✓' },
  { to: '/watchlists', label: 'Watchlists', icon: '★', auth: true },
  { to: '/alerts', label: 'Alerts', icon: '🔔', auth: true },
]

const linkClass = ({ isActive }: { isActive: boolean }) =>
  `flex items-center gap-2.5 rounded-lg px-3 py-2 text-sm font-medium transition ${
    isActive ? 'bg-brand-50 text-brand-700' : 'text-slate-600 hover:bg-slate-100 hover:text-slate-900'
  }`

function LiveDot() {
  const { status } = useLive()
  const style = status === 'open' ? 'bg-emerald-500' : status === 'connecting' ? 'bg-amber-400 animate-pulse' : 'bg-slate-300'
  const text = { open: 'Live updates connected', connecting: 'Connecting to live updates…', closed: 'Live updates offline' }[status]
  return (
    <span className="inline-flex items-center gap-1.5 text-xs text-slate-500" title={text}>
      <span className={`h-2 w-2 rounded-full ${style}`} aria-hidden />
      <span className="hidden sm:inline">{status === 'open' ? 'Live' : status === 'connecting' ? 'Connecting' : 'Offline'}</span>
      <span className="sr-only">{text}</span>
    </span>
  )
}

function Bell() {
  const { isAuthenticated } = useAuth()
  const unread = useUnreadCount(isAuthenticated)
  if (!isAuthenticated) return null
  const n = unread.data ?? 0
  return (
    <Link to="/alerts?tab=notifications" className="btn-ghost relative px-2" aria-label={`Notifications, ${n} unread`}>
      <span aria-hidden>🔔</span>
      {n > 0 && (
        <span className="absolute -right-0.5 -top-0.5 min-w-4 rounded-full bg-red-600 px-1 text-center text-[10px] font-bold leading-4 text-white">
          {n > 99 ? '99+' : n}
        </span>
      )}
    </Link>
  )
}

function UserMenu() {
  const { user, isAuthenticated, logout } = useAuth()
  const navigate = useNavigate()
  if (!isAuthenticated || !user) {
    return (
      <div className="flex items-center gap-2">
        <Link to="/login" className="btn-secondary">
          Log in
        </Link>
        <Link to="/register" className="btn-primary hidden sm:inline-flex">
          Sign up
        </Link>
      </div>
    )
  }
  return (
    <div className="flex items-center gap-1">
      <Link to="/settings" className="btn-ghost max-w-40 truncate" title={user.email}>
        {user.full_name || user.email}
      </Link>
      <button
        className="btn-ghost"
        onClick={() => {
          logout()
          navigate('/')
        }}
      >
        Log out
      </button>
    </div>
  )
}

function StatusLine() {
  const market = useMarketStatus()
  if (!market.data) return null
  return (
    <div className="hidden items-center gap-2 md:flex">
      <MarketStateBadge market={market.data} />
      <span className="text-xs text-slate-400">{formatTime(market.data.as_of)}</span>
    </div>
  )
}

function Footer() {
  const health = useHealth()
  const status = health.data?.status
  const color = status === 'ok' ? 'bg-emerald-500' : status === 'degraded' ? 'bg-amber-400' : 'bg-red-500'
  return (
    <footer className="mt-10 border-t border-slate-200 bg-white px-4 py-4 text-xs text-slate-500">
      <div className="mx-auto flex max-w-7xl flex-wrap items-start justify-between gap-3">
        <p className="max-w-3xl">{DISCLAIMER} Prices come from a free, delayed provider; timestamps are shown in IST.</p>
        <p className="inline-flex items-center gap-1.5" title={health.error ? 'API unreachable' : `Environment: ${health.data?.environment}`}>
          <span className={`h-2 w-2 rounded-full ${health.isError ? 'bg-red-500' : status ? color : 'bg-slate-300'}`} aria-hidden />
          API {health.isError ? 'unreachable' : status ? `${status} · v${health.data?.version}` : 'checking…'}
        </p>
      </div>
    </footer>
  )
}

export function Layout(): ReactNode {
  const [open, setOpen] = useState(false)
  const { isAuthenticated } = useAuth()
  const items = NAV.filter((n) => !n.auth || isAuthenticated)

  const nav = (
    <nav className="flex flex-col gap-1 p-3" aria-label="Main">
      {items.map((n) => (
        <NavLink key={n.to} to={n.to} end={n.to === '/'} className={linkClass} onClick={() => setOpen(false)}>
          <span className="w-4 text-center text-slate-400" aria-hidden>
            {n.icon}
          </span>
          {n.label}
        </NavLink>
      ))}
      {isAuthenticated && (
        <NavLink to="/settings" className={linkClass} onClick={() => setOpen(false)}>
          <span className="w-4 text-center text-slate-400" aria-hidden>
            ⚙
          </span>
          Settings
        </NavLink>
      )}
    </nav>
  )

  return (
    <div className="flex min-h-screen flex-col">
      <header className="sticky top-0 z-30 flex h-14 items-center gap-3 border-b border-slate-200 bg-white/90 px-3 backdrop-blur sm:px-4">
        <button className="btn-ghost px-2 lg:hidden" aria-label="Open menu" aria-expanded={open} onClick={() => setOpen((v) => !v)}>
          ☰
        </button>
        <Link to="/" className="flex items-center gap-2 font-semibold tracking-tight text-slate-900">
          <span className="grid h-7 w-7 place-items-center rounded-lg bg-brand-600 text-sm text-white" aria-hidden>
            ₹
          </span>
          <span className="hidden sm:inline">Market Intelligence</span>
        </Link>
        <div className="ml-2 flex-1">
          <StatusLine />
        </div>
        <LiveDot />
        <Bell />
        <UserMenu />
      </header>

      <div className="mx-auto flex w-full max-w-7xl flex-1">
        <aside className="hidden w-52 shrink-0 border-r border-slate-200 bg-white lg:block">
          <div className="sticky top-14">{nav}</div>
        </aside>

        {open && (
          <div className="fixed inset-0 top-14 z-20 lg:hidden" role="dialog" aria-modal="true">
            <button className="absolute inset-0 bg-slate-900/30" aria-label="Close menu" onClick={() => setOpen(false)} />
            <div className="relative h-full w-60 bg-white shadow-xl">{nav}</div>
          </div>
        )}

        <main className="min-w-0 flex-1 px-3 py-5 sm:px-6">
          <Outlet />
        </main>
      </div>
      <Footer />
    </div>
  )
}
