import { useState } from 'react'
import { useAuth } from '../auth'
import { Badge, Button, Card, Empty, ErrorBanner, PageHeader, Spinner } from '../components/ui'
import { errorMessage, patch, put } from '../lib/api'
import { dateTime, phone, relative, time } from '../lib/format'
import { outcome } from '../lib/labels'
import { Link } from '../lib/router'
import type { Booking, Callback, CallSummary } from '../lib/types'
import { useApi } from '../lib/useApi'

function AiSwitch() {
  const { me, isOwner, refreshMe } = useAuth()
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const on = me?.tenant.ai_enabled ?? false

  async function toggle() {
    const next = !on
    if (!next && !confirm('Switch the AI off? Calls will go straight to your fallback number.')) return
    setBusy(true)
    setError(null)
    try {
      await put('/api/v1/business/ai', { enabled: next })
      await refreshMe()
    } catch (e) {
      setError(errorMessage(e))
    } finally {
      setBusy(false)
    }
  }

  return (
    <Card>
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <p className="font-medium">{on ? 'Your AI receptionist is answering calls' : 'AI is switched off'}</p>
          <p className="text-sm text-slate-500">
            {on
              ? 'Switch it off at any time; calls then go straight to your fallback number.'
              : 'Calls are going straight to your fallback number.'}
          </p>
        </div>
        {isOwner ? (
          <Button tone={on ? 'danger' : 'primary'} onClick={() => void toggle()} disabled={busy}>
            {on ? 'Switch AI off' : 'Switch AI on'}
          </Button>
        ) : (
          <Badge tone={on ? 'green' : 'amber'}>{on ? 'On' : 'Off'}</Badge>
        )}
      </div>
      <div className="mt-3">
        <ErrorBanner message={error} />
      </div>
    </Card>
  )
}

export default function Today() {
  const { canEdit } = useAuth()
  const [[from, to]] = useState(() => {
    const now = Date.now()
    return [new Date(now).toISOString(), new Date(now + 2 * 86400000).toISOString()]
  })
  const callbacks = useApi<Callback[]>('/api/v1/callbacks?limit=5')
  const bookings = useApi<Booking[]>(
    `/api/v1/bookings?from=${encodeURIComponent(from)}&to=${encodeURIComponent(to)}`,
  )
  const calls = useApi<CallSummary[]>('/api/v1/calls?limit=6')

  async function done(id: string) {
    await patch(`/api/v1/callbacks/${id}`, { status: 'done' })
    callbacks.reload()
  }

  return (
    <>
      <PageHeader title="Today" />
      <div className="space-y-5">
        <AiSwitch />
        <div className="grid gap-5 lg:grid-cols-2">
          <Card title="Callbacks to do" action={<Link to="/callbacks" className="text-sm text-blue-700 hover:underline">All</Link>}>
            <ErrorBanner message={callbacks.error} />
            {callbacks.loading && !callbacks.data ? (
              <Spinner />
            ) : callbacks.data?.length ? (
              <ul className="divide-y divide-slate-100">
                {callbacks.data.map((cb) => (
                  <li key={cb.id} className="flex items-start justify-between gap-3 py-2.5">
                    <div className="min-w-0">
                      <p className="text-sm font-medium">
                        {cb.priority === 'urgent' && <Badge tone="red">Urgent</Badge>}{' '}
                        {cb.contact.name || 'Caller'} · {phone(cb.contact.phone_e164)}
                      </p>
                      <p className="truncate text-sm text-slate-600">{cb.reason}</p>
                      <p className="text-xs text-slate-500">
                        {cb.preferred_time ? `Prefers: ${cb.preferred_time} · ` : ''}
                        {relative(cb.created_at)}
                      </p>
                    </div>
                    {canEdit && (
                      <Button onClick={() => void done(cb.id)} className="shrink-0">
                        Done
                      </Button>
                    )}
                  </li>
                ))}
              </ul>
            ) : (
              <Empty>No callbacks waiting.</Empty>
            )}
          </Card>

          <Card title="Bookings: next 2 days" action={<Link to="/bookings" className="text-sm text-blue-700 hover:underline">All</Link>}>
            <ErrorBanner message={bookings.error} />
            {bookings.loading && !bookings.data ? (
              <Spinner />
            ) : bookings.data?.length ? (
              <ul className="divide-y divide-slate-100">
                {bookings.data.map((b) => (
                  <li key={b.id} className="py-2.5 text-sm">
                    <p className="font-medium">
                      {dateTime(b.starts_at)}–{time(b.ends_at)} · {b.service_name}
                    </p>
                    <p className="text-slate-600">
                      {b.contact_name || 'Customer'} · {b.address_line1}, {b.postcode} · {b.engineer_name}
                    </p>
                  </li>
                ))}
              </ul>
            ) : (
              <Empty>No bookings in the next two days.</Empty>
            )}
          </Card>
        </div>

        <Card title="Latest calls" action={<Link to="/calls" className="text-sm text-blue-700 hover:underline">All</Link>}>
          <ErrorBanner message={calls.error} />
          {calls.loading && !calls.data ? (
            <Spinner />
          ) : calls.data?.length ? (
            <ul className="divide-y divide-slate-100">
              {calls.data.map((c) => {
                const o = outcome(c.outcome)
                return (
                  <li key={c.id}>
                    <Link to={`/calls/${c.id}`} className="flex items-center justify-between gap-3 py-2.5 text-sm hover:bg-slate-50">
                      <span className="min-w-0 truncate">
                        <span className="font-medium">{c.contact_name || phone(c.caller_e164)}</span>
                        <span className="text-slate-500"> · {relative(c.started_at)}</span>
                      </span>
                      <Badge tone={o.tone}>{o.label}</Badge>
                    </Link>
                  </li>
                )
              })}
            </ul>
          ) : (
            <Empty>No calls yet.</Empty>
          )}
        </Card>
      </div>
    </>
  )
}
