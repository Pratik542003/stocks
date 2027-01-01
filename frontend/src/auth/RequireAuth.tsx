import { Navigate, Outlet, useLocation } from 'react-router-dom'

import { Spinner } from '@/components/ui'

import { useAuth } from './context'

/** Pages that need an account (watchlists, alerts, settings) redirect to the login page. */
export function RequireAuth() {
  const { isAuthenticated, loading } = useAuth()
  const location = useLocation()
  if (loading) return <Spinner label="Checking your session…" />
  if (!isAuthenticated) return <Navigate to="/login" replace state={{ from: location.pathname + location.search }} />
  return <Outlet />
}
