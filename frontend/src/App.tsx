import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { lazy, Suspense, useEffect, type ReactNode } from 'react'
import { BrowserRouter, Route, Routes, useLocation } from 'react-router-dom'

import { ApiError } from '@/api/client'
import { AuthProvider } from '@/auth/AuthProvider'
import { RequireAuth } from '@/auth/RequireAuth'
import { Layout } from '@/components/Layout'
import { ToastProvider } from '@/components/ToastProvider'
import { Spinner } from '@/components/ui'
import { LiveProvider } from '@/realtime/LiveProvider'

const Dashboard = lazy(() => import('@/pages/Dashboard'))
const News = lazy(() => import('@/pages/News'))
const NewsDetail = lazy(() => import('@/pages/NewsDetail'))
const Stocks = lazy(() => import('@/pages/Stocks'))
const StockDetail = lazy(() => import('@/pages/StockDetail'))
const Sectors = lazy(() => import('@/pages/Sectors'))
const SectorDetail = lazy(() => import('@/pages/SectorDetail'))
const Events = lazy(() => import('@/pages/Events'))
const Backtest = lazy(() => import('@/pages/Backtest'))
const Watchlists = lazy(() => import('@/pages/Watchlists'))
const WatchlistDetail = lazy(() => import('@/pages/WatchlistDetail'))
const Alerts = lazy(() => import('@/pages/Alerts'))
const Settings = lazy(() => import('@/pages/Settings'))
const NotFound = lazy(() => import('@/pages/NotFound'))
const LoginPage = lazy(() => import('@/pages/Auth').then((m) => ({ default: m.LoginPage })))
const RegisterPage = lazy(() => import('@/pages/Auth').then((m) => ({ default: m.RegisterPage })))

const queryClient = new QueryClient({
  defaultOptions: {
    queries: {
      staleTime: 30_000,
      refetchOnWindowFocus: false,
      // A 4xx will not fix itself on retry; only transient failures are retried.
      retry: (count, error) => !(error instanceof ApiError && error.status >= 400 && error.status < 500) && count < 2,
    },
  },
})

/** Scrolls to the top on navigation, like a normal multi-page site. */
function ScrollToTop(): ReactNode {
  const { pathname } = useLocation()
  useEffect(() => {
    window.scrollTo({ top: 0 })
  }, [pathname])
  return null
}

export default function App() {
  return (
    <QueryClientProvider client={queryClient}>
      <BrowserRouter>
        <ToastProvider>
          <AuthProvider>
            <LiveProvider>
              <ScrollToTop />
              <Suspense fallback={<Spinner label="Loading…" className="py-24" />}>
                <Routes>
                  <Route element={<Layout />}>
                    <Route index element={<Dashboard />} />
                    <Route path="news" element={<News />} />
                    <Route path="news/:id" element={<NewsDetail />} />
                    <Route path="stocks" element={<Stocks />} />
                    <Route path="stocks/:ticker" element={<StockDetail />} />
                    <Route path="sectors" element={<Sectors />} />
                    <Route path="sectors/:slug" element={<SectorDetail />} />
                    <Route path="events" element={<Events />} />
                    <Route path="backtest" element={<Backtest />} />
                    <Route path="login" element={<LoginPage />} />
                    <Route path="register" element={<RegisterPage />} />
                    <Route element={<RequireAuth />}>
                      <Route path="watchlists" element={<Watchlists />} />
                      <Route path="watchlists/:id" element={<WatchlistDetail />} />
                      <Route path="alerts" element={<Alerts />} />
                      <Route path="settings" element={<Settings />} />
                    </Route>
                    <Route path="*" element={<NotFound />} />
                  </Route>
                </Routes>
              </Suspense>
            </LiveProvider>
          </AuthProvider>
        </ToastProvider>
      </BrowserRouter>
    </QueryClientProvider>
  )
}
