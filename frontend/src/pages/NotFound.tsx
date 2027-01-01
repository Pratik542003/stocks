import { Link } from 'react-router-dom'

import { EmptyState } from '@/components/ui'

export default function NotFound() {
  return (
    <EmptyState
      title="Page not found"
      hint="The address may be mistyped, or the page has moved."
      action={
        <Link to="/" className="btn-primary">
          Back to the dashboard
        </Link>
      }
    />
  )
}
