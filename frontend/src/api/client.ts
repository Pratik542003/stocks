import axios, { AxiosError } from 'axios'

const TOKEN_KEY = 'mi.token'

export const tokenStore = {
  get: (): string | null => {
    try {
      return localStorage.getItem(TOKEN_KEY)
    } catch {
      return null
    }
  },
  set: (token: string) => {
    try {
      localStorage.setItem(TOKEN_KEY, token)
    } catch {
      /* storage unavailable (private mode): the session just will not persist */
    }
  },
  clear: () => {
    try {
      localStorage.removeItem(TOKEN_KEY)
    } catch {
      /* ignore */
    }
  },
}

/** Empty string means "same origin" (the Vite dev proxy or a reverse proxy in production). */
export const API_BASE = (import.meta.env.VITE_API_BASE_URL ?? '').replace(/\/$/, '')

/** Normalised error: the backend always answers `{ error: { code, message, details }, request_id }`. */
export class ApiError extends Error {
  status: number
  code: string
  details: unknown
  requestId?: string

  constructor(message: string, status: number, code: string, details?: unknown, requestId?: string) {
    super(message)
    this.name = 'ApiError'
    this.status = status
    this.code = code
    this.details = details
    this.requestId = requestId
  }
}

let unauthorizedHandler: (() => void) | null = null
/** Registered by the auth provider so an expired token logs the user out everywhere. */
export const onUnauthorized = (handler: (() => void) | null) => {
  unauthorizedHandler = handler
}

export const api = axios.create({ baseURL: `${API_BASE}/api/v1`, timeout: 30_000 })

api.interceptors.request.use((config) => {
  const token = tokenStore.get()
  if (token) config.headers.set('Authorization', `Bearer ${token}`)
  return config
})

api.interceptors.response.use(
  (response) => response,
  (error: unknown) => {
    if (!(error instanceof AxiosError)) throw error
    const status = error.response?.status ?? 0
    const body = error.response?.data as
      | { error?: { code?: string; message?: string; details?: unknown }; request_id?: string; detail?: unknown }
      | undefined
    if (status === 401 && tokenStore.get() && !error.config?.url?.includes('/auth/token')) {
      unauthorizedHandler?.()
    }
    if (!error.response) {
      const offline = error.code === 'ECONNABORTED' ? 'The request timed out.' : 'Cannot reach the server. Is the backend running?'
      throw new ApiError(offline, 0, 'network_error')
    }
    throw new ApiError(
      body?.error?.message ?? `Request failed (HTTP ${status})`,
      status,
      body?.error?.code ?? 'http_error',
      body?.error?.details,
      body?.request_id,
    )
  },
)

type Params = Record<string, string | number | boolean | null | undefined>

/** Drops empty values so optional filters never reach the URL as `?q=`. */
export const clean = (params: Params): Record<string, string | number | boolean> => {
  const out: Record<string, string | number | boolean> = {}
  for (const [key, value] of Object.entries(params)) {
    if (value !== undefined && value !== null && value !== '') out[key] = value
  }
  return out
}

export const errorMessage = (error: unknown): string => {
  if (error instanceof ApiError) return error.message
  if (error instanceof Error) return error.message
  return 'Something went wrong.'
}
