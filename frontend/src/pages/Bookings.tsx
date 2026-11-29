import { useState } from 'react'
import { useAuth } from '../auth'
import { Badge, Button, Card, Empty, ErrorBanner, PageHeader, Spinner } from '../components/ui'
import { errorMessage, patch } from '../lib/api'
import { dateTime, phone, time } from '../lib/format'
import { Link } from '../lib/router'
import type { Booking, BookingStatus } from '../lib/types'
import { useApi } from '../lib/useApi'

const TONE = { confirmed: 'blue', completed: 'green', cancelled: 'slate' } as const

export default function Bookings() {
  const { canEdit } = useAuth()
  const [from] = useState(() => new Date(Date.now() - 86400000).toISOString())
  const [to] = useState(() => new Date(Date.now() + 30 * 86400000).toISOString())
  const [showCancelled, setShowCancelled] = useState(false)
  const bookings = useApi<Booking[]>(
    `/api/v1/bookings?from=${encodeURIComponent(from)}&to=${encodeURIComponent(to)}` +
      (showCancelled ? '&include_cancelled=true' : ''),
  )
  const [error, setError] = useState<string | null>(null)

  async function set(id: string, status: BookingStatus) {
    if (status === 'cancelled' && !confirm('Cancel this booking? The customer is not told automatically.')) return
    try {
      await patch(`/api/v1/bookings/${id}`, { status })
      setError(null)
      bookings.reload()
    } catch (e) {
      setError(errorMessage(e))
    }
  }

  return (
    <>
      <PageHeader
        title="Bookings"
        action={
          <label className="flex items-center gap-2 text-sm text-slate-600">
            <input type="checkbox" checked={showCancelled} onChange={(e) => setShowCancelled(e.target.checked)} />
            Show cancelled
          </label>
        }
      />
      <p className="-mt-3 mb-4 text-sm text-slate-500">Yesterday to 30 days ahead.</p>
      <Card>
        <ErrorBanner message={error ?? bookings.error} />
        {bookings.loading && !bookings.data ? (
          <Spinner />
        ) : bookings.data?.length ? (
          <ul className="divide-y divide-slate-100">
            {bookings.data.map((b) => (
              <li key={b.id} className="flex flex-wrap items-start justify-between gap-3 py-3">
                <div className="min-w-0 flex-1 text-sm">
                  <p className="font-medium">
                    {dateTime(b.starts_at)}–{time(b.ends_at)} · {b.service_name}{' '}
                    <Badge tone={TONE[b.status]}>{b.status}</Badge>
                  </p>
                  <p className="text-slate-700">
                    {b.contact_name || 'Customer'} · {phone(b.contact_phone_e164)} · {b.address_line1}, {b.postcode}
                  </p>
                  <p className="text-xs text-slate-500">
                    Engineer: {b.engineer_name} · {b.source === 'voice' ? 'Booked by the AI' : 'Booked in dashboard'}
                    {b.call_id && (
                      <>
                        {' · '}
                        <Link to={`/calls/${b.call_id}`} className="text-blue-700 hover:underline">
                          call
                        </Link>
                      </>
                    )}
                    {b.notes ? ` · Notes: ${b.notes}` : ''}
                  </p>
                </div>
                {canEdit && b.status === 'confirmed' && (
                  <div className="flex shrink-0 gap-2">
                    <Button onClick={() => void set(b.id, 'completed')}>Completed</Button>
                    <Button tone="danger" onClick={() => void set(b.id, 'cancelled')}>
                      Cancel
                    </Button>
                  </div>
                )}
              </li>
            ))}
          </ul>
        ) : (
          <Empty>No bookings in this period.</Empty>
        )}
      </Card>
    </>
  )
}
