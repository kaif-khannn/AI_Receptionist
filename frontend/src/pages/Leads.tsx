import { useState } from 'react'
import { useAuth } from '../auth'
import { Badge, Card, Empty, ErrorBanner, PageHeader, Select, Spinner } from '../components/ui'
import { errorMessage, patch } from '../lib/api'
import { label, phone, relative } from '../lib/format'
import { LEAD_STATUSES, URGENCY_TONE } from '../lib/labels'
import { Link } from '../lib/router'
import type { Lead, LeadStatus } from '../lib/types'
import { useApi } from '../lib/useApi'

export default function Leads() {
  const { canEdit } = useAuth()
  const [filter, setFilter] = useState<LeadStatus | ''>('')
  const leads = useApi<Lead[]>(`/api/v1/leads?limit=100${filter ? `&status=${filter}` : ''}`)
  const [error, setError] = useState<string | null>(null)

  async function setStatus(id: string, status: LeadStatus) {
    try {
      await patch(`/api/v1/leads/${id}`, { status })
      setError(null)
      leads.reload()
    } catch (e) {
      setError(errorMessage(e))
    }
  }

  return (
    <>
      <PageHeader
        title="Leads"
        action={
          <div className="w-48">
            <Select value={filter} onChange={(e) => setFilter(e.target.value as LeadStatus | '')} aria-label="Filter by status">
              <option value="">All statuses</option>
              {LEAD_STATUSES.map((s) => (
                <option key={s} value={s}>
                  {label(s)}
                </option>
              ))}
            </Select>
          </div>
        }
      />
      <Card>
        <ErrorBanner message={error ?? leads.error} />
        {leads.loading && !leads.data ? (
          <Spinner />
        ) : leads.data?.length ? (
          <ul className="divide-y divide-slate-100">
            {leads.data.map((lead) => (
              <li key={lead.id} className="flex flex-wrap items-start justify-between gap-3 py-3">
                <div className="min-w-0 flex-1">
                  <p className="text-sm font-medium">
                    {lead.contact.name || 'Caller'} · {phone(lead.contact.phone_e164)}{' '}
                    {lead.urgency !== 'routine' && (
                      <Badge tone={URGENCY_TONE[lead.urgency]}>{label(lead.urgency)}</Badge>
                    )}
                  </p>
                  <p className="text-sm text-slate-600">
                    {lead.service_name ? `${lead.service_name} · ` : ''}
                    {lead.summary}
                  </p>
                  <p className="text-xs text-slate-500">
                    {lead.postcode ? `${lead.postcode} · ` : ''}
                    {lead.preferred_time ? `Prefers: ${lead.preferred_time} · ` : ''}
                    {relative(lead.created_at)}
                    {lead.source_call_id && (
                      <>
                        {' · '}
                        <Link to={`/calls/${lead.source_call_id}`} className="text-blue-700 hover:underline">
                          call
                        </Link>
                      </>
                    )}
                  </p>
                </div>
                <div className="w-44 shrink-0">
                  {canEdit ? (
                    <Select
                      value={lead.status}
                      aria-label="Lead status"
                      onChange={(e) => void setStatus(lead.id, e.target.value as LeadStatus)}
                    >
                      {LEAD_STATUSES.map((s) => (
                        <option key={s} value={s}>
                          {label(s)}
                        </option>
                      ))}
                    </Select>
                  ) : (
                    <Badge>{label(lead.status)}</Badge>
                  )}
                </div>
              </li>
            ))}
          </ul>
        ) : (
          <Empty>No leads{filter ? ' with this status' : ' yet'}.</Empty>
        )}
      </Card>
    </>
  )
}
