import { useCallback, useEffect, useState } from 'react'
import { useSearchParams } from 'react-router-dom'

type Patch = Record<string, string | number | boolean | null | undefined>

/** Filter state kept in the URL, so views can be bookmarked, shared and survive a refresh. */
export function useUrlParams() {
  const [params, setParams] = useSearchParams()

  const get = useCallback((key: string, fallback = '') => params.get(key) ?? fallback, [params])
  const getInt = useCallback(
    (key: string, fallback: number) => {
      const n = Number.parseInt(params.get(key) ?? '', 10)
      return Number.isFinite(n) && n > 0 ? n : fallback
    },
    [params],
  )

  const set = useCallback(
    (patch: Patch) => {
      const next = new URLSearchParams(params)
      for (const [key, value] of Object.entries(patch)) {
        if (value === undefined || value === null || value === '' || value === false) next.delete(key)
        else next.set(key, String(value))
      }
      // Changing a filter returns to the first page unless the page itself is being set.
      if (!('page' in patch)) next.delete('page')
      setParams(next, { replace: true })
    },
    [params, setParams],
  )

  return { get, getInt, set }
}

export function useDebounced<T>(value: T, delay = 350): T {
  const [debounced, setDebounced] = useState(value)
  useEffect(() => {
    const id = window.setTimeout(() => setDebounced(value), delay)
    return () => window.clearTimeout(id)
  }, [value, delay])
  return debounced
}
