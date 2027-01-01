import { createContext, useContext } from 'react'

export type ToastKind = 'success' | 'error' | 'info' | 'alert'

export interface ToastInput {
  kind?: ToastKind
  title: string
  body?: string
  /** Milliseconds before it disappears; 0 keeps it until dismissed. */
  duration?: number
}

export const ToastContext = createContext<((toast: ToastInput) => void) | null>(null)

export const useToast = () => {
  const push = useContext(ToastContext)
  if (!push) throw new Error('useToast must be used inside <ToastProvider>')
  return push
}
