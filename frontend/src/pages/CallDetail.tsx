import { Badge, Card, Empty, ErrorBanner, PageHeader, Spinner } from '../components/ui'
import { dateTime, duration, label, phone } from '../lib/format'
import { URGENCY_TONE, outcome } from '../lib/labels'
import { Link } from '../lib/router'
import type { CallDetail as Detail } from '../lib/types'
import { useApi } from '../lib/useApi'

function seconds(ms: number | null): string {
  if (ms === null) return ''
  const s = Math.round(ms / 1000)
  return `${Math.floor(s / 60)}:${String(s % 60).padStart(2, '0')}`
}

export default function CallDetail({ id }: { id: string }) {
  const { data: call, error, loading } = useApi<Detail>(`/api/v1/calls/${id}`)
  if (loading && !call) return <Spinner />
  if (!call) return <ErrorBanner message={error ?? 'Call not found'} />
  const o = outcome(call.outcome)

  return (
    <>
      <p className="mb-2 text-sm">
        <Link to="/calls" className="text-blue-700 hover:underline">
          ← Calls
        </Link>
      </p>
      <PageHeader title={`Call from ${call.contact_name || phone(call.caller_e164)}`} action={<Badge tone={o.tone}>{o.label}</Badge>} />
      <div className="grid gap-5 lg:grid-cols-3">
        <div className="space-y-5 lg:col-span-1">
          <Card title="Details">
            <dl className="grid grid-cols-3 gap-y-2 text-sm">
              <dt className="text-slate-500">When</dt>
              <dd className="col-span-2">{dateTime(call.started_at)}</dd>
              <dt className="text-slate-500">Length</dt>
              <dd className="col-span-2">{duration(call.duration_s)}</dd>
              <dt className="text-slate-500">Caller ID</dt>
              <dd className="col-span-2">{phone(call.caller_e164)}</dd>
              <dt className="text-slate-500">Ended</dt>
              <dd className="col-span-2">{label(call.ended_reason)}</dd>
            </dl>
          </Card>
          {call.lead && (
            <Card title="Enquiry">
              <dl className="grid grid-cols-3 gap-y-2 text-sm">
                <dt className="text-slate-500">Name</dt>
                <dd className="col-span-2">{call.lead.contact.name || '-'}</dd>
                <dt className="text-slate-500">Contact</dt>
                <dd className="col-span-2">{phone(call.lead.contact.phone_e164)}</dd>
                <dt className="text-slate-500">Postcode</dt>
                <dd className="col-span-2">{call.lead.postcode ?? '-'}</dd>
                <dt className="text-slate-500">Service</dt>
                <dd className="col-span-2">{call.lead.service_name ?? '-'}</dd>
                <dt className="text-slate-500">Urgency</dt>
                <dd className="col-span-2">
                  <Badge tone={URGENCY_TONE[call.lead.urgency]}>{label(call.lead.urgency)}</Badge>
                </dd>
                <dt className="text-slate-500">Status</dt>
                <dd className="col-span-2">{label(call.lead.status)}</dd>
                <dt className="text-slate-500">Notes</dt>
                <dd className="col-span-2">{call.lead.summary ?? '-'}</dd>
              </dl>
            </Card>
          )}
          {call.callbacks.map((cb) => (
            <Card key={cb.id} title={cb.priority === 'urgent' ? 'Urgent callback' : 'Callback'}>
              <p className="text-sm">{cb.reason}</p>
              <p className="mt-1 text-xs text-slate-500">
                {cb.preferred_time ? `Prefers: ${cb.preferred_time} · ` : ''}
                {label(cb.status)}
              </p>
            </Card>
          ))}
        </div>
        <div className="space-y-5 lg:col-span-2">
          {call.summary && (
            <Card title="Summary">
              <p className="text-sm whitespace-pre-line">{call.summary}</p>
            </Card>
          )}
          <Card title="Transcript">
            {call.transcript.length ? (
              <ol className="space-y-2.5">
                {call.transcript.map((line, i) => (
                  <li key={i} className={`flex gap-3 text-sm ${line.speaker === 'caller' ? '' : 'text-slate-600'}`}>
                    <span className="w-10 shrink-0 text-right text-xs text-slate-400 tabular-nums">
                      {seconds(line.offset_ms)}
                    </span>
                    <span>
                      <span className={`font-medium ${line.speaker === 'caller' ? 'text-slate-900' : 'text-blue-800'}`}>
                        {line.speaker === 'caller' ? 'Caller' : 'AI'}:
                      </span>{' '}
                      {line.content}
                    </span>
                  </li>
                ))}
              </ol>
            ) : (
              <Empty>No transcript (still in progress, or removed after the retention period).</Empty>
            )}
          </Card>
        </div>
      </div>
    </>
  )
}
