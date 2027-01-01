import { useQuery, useQueryClient } from '@tanstack/react-query'
import { useCallback, useEffect, useMemo, useState, type ReactNode } from 'react'

import { api, onUnauthorized, tokenStore } from '@/api/client'
import type { UserRead } from '@/api/types'

import { AuthContext, type AuthState } from './context'

export function AuthProvider({ children }: { children: ReactNode }) {
  const qc = useQueryClient()
  const [token, setToken] = useState<string | null>(() => tokenStore.get())

  const me = useQuery({
    queryKey: ['me'],
    queryFn: async () => (await api.get<UserRead>('/auth/me')).data,
    enabled: token !== null,
    retry: false,
    staleTime: 5 * 60_000,
  })

  const logout = useCallback(() => {
    tokenStore.clear()
    setToken(null)
    qc.clear()
  }, [qc])

  useEffect(() => {
    onUnauthorized(logout)
    return () => onUnauthorized(null)
  }, [logout])

  const login = useCallback(
    async (email: string, password: string) => {
      const body = new URLSearchParams({ username: email, password })
      const { data } = await api.post<{ access_token: string }>('/auth/token', body, {
        headers: { 'Content-Type': 'application/x-www-form-urlencoded' },
      })
      tokenStore.set(data.access_token)
      await qc.invalidateQueries({ queryKey: ['me'] })
      setToken(data.access_token)
    },
    [qc],
  )

  const register = useCallback(
    async (email: string, password: string, fullName?: string) => {
      await api.post('/auth/register', { email, password, full_name: fullName || null })
      await login(email, password)
    },
    [login],
  )

  const value = useMemo<AuthState>(
    () => ({
      user: token ? (me.data ?? null) : null,
      loading: token !== null && me.isPending,
      isAuthenticated: token !== null && !!me.data,
      login,
      register,
      logout,
    }),
    [token, me.data, me.isPending, login, register, logout],
  )

  return <AuthContext.Provider value={value}>{children}</AuthContext.Provider>
}
