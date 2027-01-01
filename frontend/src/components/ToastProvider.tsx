import { useCallback, useRef, useState, type ReactNode } from 'react'

import { ToastContext, type ToastInput, type ToastKind } from './toast-context'

interface Toast extends ToastInput {
  id: number
  kind: ToastKind
}

const STYLE: Record<ToastKind, string> = {
  success: 'border-emerald-200 bg-emerald-50 text-emerald-900',
  error: 'border-red-200 bg-red-50 text-red-900',
  info: 'border-slate-200 bg-white text-slate-800',
  alert: 'border-amber-300 bg-amber-50 text-amber-950',
}

export function ToastProvider({ children }: { children: ReactNode }) {
  const [toasts, setToasts] = useState<Toast[]>([])
  const next = useRef(1)

  const dismiss = useCallback((id: number) => setToasts((all) => all.filter((t) => t.id !== id)), [])

  const push = useCallback(
    (input: ToastInput) => {
      const id = next.current++
      setToasts((all) => [...all.slice(-3), { ...input, id, kind: input.kind ?? 'info' }])
      const duration = input.duration ?? (input.kind === 'error' ? 8000 : 5000)
      if (duration > 0) window.setTimeout(() => dismiss(id), duration)
    },
    [dismiss],
  )

  return (
    <ToastContext.Provider value={push}>
      {children}
      <div
        className="pointer-events-none fixed inset-x-0 bottom-0 z-50 flex flex-col items-end gap-2 p-4 sm:bottom-4 sm:right-4 sm:left-auto"
        role="region"
        aria-label="Notifications"
        aria-live="polite"
      >
        {toasts.map((t) => (
          <div
            key={t.id}
            className={`pointer-events-auto w-full max-w-sm rounded-lg border p-3 text-sm shadow-lg ${STYLE[t.kind]}`}
            role={t.kind === 'error' ? 'alert' : 'status'}
          >
            <div className="flex items-start justify-between gap-3">
              <div className="min-w-0">
                <p className="font-semibold">{t.title}</p>
                {t.body && <p className="mt-0.5 whitespace-pre-line break-words text-[13px] opacity-90">{t.body}</p>}
              </div>
              <button className="shrink-0 text-lg leading-none opacity-50 hover:opacity-100" onClick={() => dismiss(t.id)} aria-label="Dismiss">
                ×
              </button>
            </div>
          </div>
        ))}
      </div>
    </ToastContext.Provider>
  )
}
