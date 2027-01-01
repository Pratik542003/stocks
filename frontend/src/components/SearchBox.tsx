import { useEffect, useState } from 'react'

import { useDebounced } from '@/hooks/useUrlParams'

/** Text filter that writes to its parent only after the user pauses typing. */
export function SearchBox({
  value,
  onChange,
  placeholder,
  label = 'Search',
  className = '',
}: {
  value: string
  onChange: (value: string) => void
  placeholder?: string
  label?: string
  className?: string
}) {
  const [text, setText] = useState(value)
  const [seen, setSeen] = useState(value)
  const debounced = useDebounced(text)

  // An outside change (for example "Clear filters") replaces what is typed.
  if (value !== seen) {
    setSeen(value)
    setText(value)
  }

  useEffect(() => {
    if (debounced !== value) onChange(debounced)
    // Only the user's typing (the debounced text) should push a change upwards.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [debounced])

  return (
    <label className={`block ${className}`}>
      <span className="label">{label}</span>
      <input className="input" type="search" value={text} placeholder={placeholder} onChange={(e) => setText(e.target.value)} />
    </label>
  )
}
