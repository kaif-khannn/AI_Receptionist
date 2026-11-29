import { useState } from 'react'
import { useAuth } from '../auth'
import { Badge, Button, Card, Empty, ErrorBanner, PageHeader, Spinner } from '../components/ui'
import { errorMessage, patch } from '../lib/api'
import { phone, relative } from '../lib/format'
import { Link } from '../lib/router'
import type { Callback, CallbackStatus } from '../lib/types'
import { useApi } from '../lib/useApi'

const TABS: { value: CallbackStatus; label: string }[] = [
  { value: 'open', label: 'To do' },
  { value: 'done', label: 'Done' },
  { value: 'cancelled', label: 'Cancelled' },
]

export default function Callbacks() {
  const { canEdit } = useAuth()
  const [tab, setTab] = useState<CallbackStatus>('open')
  const callbacks = useApi<Callback[]>(`/api/v1/callbacks?status=${tab}&limit=100`)
  const [error, setError] = useState<string | null>(null)

  async function set(id: string, status: CallbackStatus) {
    try {
      await patch(`/api/v1/callbacks/${id}`, { status })
      setError(null)
      callbacks.reload()
    } catch (e) {
      setError(errorMessage(e))
    }
  }

  return (
    <>
      <PageHeader title="Callbacks" />
      <div className="mb-4 flex gap-1" role="tablist">
        {TABS.map((t) => (
          <button
            key={t.value}
            type="button"
            role="tab"
            aria-selected={tab === t.value}
            onClick={() => setTab(t.value)}
            className={`rounded-md px-3 py-1.5 text-sm ${
              tab === t.value ? 'bg-white font-medium ring-1 ring-slate-300' : 'text-slate-600 hover:bg-slate-100'
            }`}
          >
            {t.label}
          </button>
        ))}
      </div>
      <Card>
        <ErrorBanner message={error ?? callbacks.error} />
        {callbacks.loading && !callbacks.data ? (
          <Spinner />
        ) : callbacks.data?.length ? (
          <ul className="divide-y divide-slate-100">
            {callbacks.data.map((cb) => (
              <li key={cb.id} className="flex flex-wrap items-start justify-between gap-3 py-3">
                <div className="min-w-0 flex-1">
                  <p className="text-sm font-medium">
                    {cb.priority === 'urgent' && <Badge tone="red">Urgent</Badge>}{' '}
                    {cb.contact.name || 'Caller'} ·{' '}
                    {cb.contact.phone_e164 ? (
                      <a href={`tel:${cb.contact.phone_e164}`} className="text-blue-700 hover:underline">
                        {phone(cb.contact.phone_e164)}
                      </a>
                    ) : (
                      'no number'
                    )}
                  </p>
                  <p className="text-sm text-slate-700">{cb.reason}</p>
                  <p className="text-xs text-slate-500">
                    {cb.preferred_time ? `Prefers: ${cb.preferred_time} · ` : ''}
                    {relative(cb.created_at)}
                    {cb.call_id && (
                      <>
                        {' · '}
                        <Link to={`/calls/${cb.call_id}`} className="text-blue-700 hover:underline">
                          call
                        </Link>
                      </>
                    )}
                  </p>
                </div>
                {canEdit && tab === 'open' && (
                  <div className="flex shrink-0 gap-2">
                    <Button tone="primary" onClick={() => void set(cb.id, 'done')}>
                      Done
                    </Button>
                    <Button tone="ghost" onClick={() => void set(cb.id, 'cancelled')}>
                      Cancel
                    </Button>
                  </div>
                )}
                {canEdit && tab !== 'open' && (
                  <Button tone="ghost" onClick={() => void set(cb.id, 'open')}>
                    Reopen
                  </Button>
                )}
              </li>
            ))}
          </ul>
        ) : (
          <Empty>{tab === 'open' ? 'Nothing to call back. 🎉' : 'None.'}</Empty>
        )}
      </Card>
    </>
  )
}
