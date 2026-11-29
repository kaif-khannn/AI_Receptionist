import { useState, type FormEvent } from 'react'
import { useAuth } from '../auth'
import { Badge, Button, Card, Empty, ErrorBanner, Field, Input, PageHeader, Spinner } from '../components/ui'
import { del, errorMessage, patch, post } from '../lib/api'
import { WEEKDAYS, hhmm, phone } from '../lib/format'
import type { Engineer, Service } from '../lib/types'
import { useApi } from '../lib/useApi'

interface DayRow {
  on: boolean
  starts_at: string
  ends_at: string
}

const defaultWeek = (): DayRow[] =>
  WEEKDAYS.map((_, day) => ({ on: day < 5, starts_at: '08:00', ends_at: '17:00' }))

function EngineerForm({
  services,
  initial,
  onDone,
  onCancel,
}: {
  services: Service[]
  initial?: Engineer
  onDone: () => void
  onCancel?: () => void
}) {
  const [name, setName] = useState(initial?.name ?? '')
  const [mobile, setMobile] = useState(initial?.phone_e164 ? phone(initial.phone_e164) : '')
  const [skills, setSkills] = useState<string[]>(initial?.service_ids ?? services.map((s) => s.id))
  const [week, setWeek] = useState<DayRow[]>(() => {
    if (!initial?.hours.length) return defaultWeek()
    return WEEKDAYS.map((_, day) => {
      const h = initial.hours.find((x) => x.weekday === day)
      return h ? { on: true, starts_at: hhmm(h.starts_at), ends_at: hhmm(h.ends_at) } : { on: false, starts_at: '08:00', ends_at: '17:00' }
    })
  })
  const [error, setError] = useState<string | null>(null)

  async function submit(e: FormEvent) {
    e.preventDefault()
    const body = {
      name,
      phone_e164: mobile.trim() || null,
      service_ids: skills,
      hours: week.flatMap((d, weekday) => (d.on ? [{ weekday, starts_at: d.starts_at, ends_at: d.ends_at }] : [])),
    }
    try {
      if (initial) await patch(`/api/v1/engineers/${initial.id}`, body)
      else await post('/api/v1/engineers', body)
      setError(null)
      onDone()
    } catch (err) {
      setError(errorMessage(err))
    }
  }

  const setDay = (day: number, change: Partial<DayRow>) =>
    setWeek(week.map((d, i) => (i === day ? { ...d, ...change } : d)))

  return (
    <form onSubmit={submit} className="space-y-4">
      <div className="grid gap-4 sm:grid-cols-2">
        <Field label="Name">
          <Input value={name} onChange={(e) => setName(e.target.value)} required />
        </Field>
        <Field label="Mobile (optional)">
          <Input value={mobile} onChange={(e) => setMobile(e.target.value)} placeholder="07911 123456" />
        </Field>
      </div>
      <fieldset>
        <legend className="mb-1 text-sm font-medium text-slate-700">Can do</legend>
        <div className="flex flex-wrap gap-x-4 gap-y-1">
          {services.map((s) => (
            <label key={s.id} className="flex items-center gap-2 text-sm">
              <input
                type="checkbox"
                checked={skills.includes(s.id)}
                onChange={(e) => setSkills(e.target.checked ? [...skills, s.id] : skills.filter((x) => x !== s.id))}
              />
              {s.name}
            </label>
          ))}
          {!services.length && <span className="text-sm text-slate-500">Add services first.</span>}
        </div>
      </fieldset>
      <fieldset>
        <legend className="mb-1 text-sm font-medium text-slate-700">Working hours (bookable)</legend>
        <div className="space-y-1.5">
          {week.map((d, day) => (
            <div key={day} className="flex flex-wrap items-center gap-3 text-sm">
              <label className="flex w-32 items-center gap-2">
                <input type="checkbox" checked={d.on} onChange={(e) => setDay(day, { on: e.target.checked })} />
                {WEEKDAYS[day]}
              </label>
              {d.on && (
                <>
                  <input type="time" aria-label={`${WEEKDAYS[day]} start`} className="rounded-md px-2 py-1 ring-1 ring-slate-300" value={d.starts_at} onChange={(e) => setDay(day, { starts_at: e.target.value })} />
                  <span>to</span>
                  <input type="time" aria-label={`${WEEKDAYS[day]} end`} className="rounded-md px-2 py-1 ring-1 ring-slate-300" value={d.ends_at} onChange={(e) => setDay(day, { ends_at: e.target.value })} />
                </>
              )}
            </div>
          ))}
        </div>
      </fieldset>
      <ErrorBanner message={error} />
      <div className="flex gap-2">
        <Button type="submit" tone="primary">
          {initial ? 'Save engineer' : 'Add engineer'}
        </Button>
        {onCancel && (
          <Button tone="ghost" onClick={onCancel}>
            Cancel
          </Button>
        )}
      </div>
    </form>
  )
}

export default function Engineers() {
  const { canEdit } = useAuth()
  const engineers = useApi<Engineer[]>('/api/v1/engineers')
  const services = useApi<Service[]>('/api/v1/services')
  const [editing, setEditing] = useState<string | null>(null)
  const [error, setError] = useState<string | null>(null)
  const names = new Map(services.data?.map((s) => [s.id, s.name]))

  async function run(action: () => Promise<unknown>) {
    try {
      await action()
      setError(null)
      engineers.reload()
    } catch (e) {
      setError(errorMessage(e))
    }
  }

  if ((engineers.loading && !engineers.data) || (services.loading && !services.data)) return <Spinner />
  return (
    <>
      <PageHeader title="Engineers" />
      <p className="-mt-3 mb-5 text-sm text-slate-600">
        The AI books visits only into these working hours, for services each engineer can do.
      </p>
      <div className="space-y-5">
        <ErrorBanner message={error ?? engineers.error ?? services.error} />
        {!engineers.data?.length && <Empty>No engineers yet: the AI can't offer bookings until you add one.</Empty>}
        {engineers.data?.map((eng) => (
          <Card
            key={eng.id}
            title={
              <span className="flex items-center gap-2">
                {eng.name} {!eng.active && <Badge>Inactive</Badge>}
              </span>
            }
            action={
              canEdit &&
              editing !== eng.id && (
                <div className="flex gap-2">
                  <Button tone="ghost" onClick={() => setEditing(eng.id)}>
                    Edit
                  </Button>
                  <Button tone="ghost" onClick={() => void run(() => patch(`/api/v1/engineers/${eng.id}`, { active: !eng.active }))}>
                    {eng.active ? 'Deactivate' : 'Activate'}
                  </Button>
                  <Button
                    tone="danger"
                    onClick={() => {
                      if (confirm(`Delete ${eng.name}?`)) void run(() => del(`/api/v1/engineers/${eng.id}`))
                    }}
                  >
                    Delete
                  </Button>
                </div>
              )
            }
          >
            {editing === eng.id && services.data ? (
              <EngineerForm
                services={services.data}
                initial={eng}
                onDone={() => {
                  setEditing(null)
                  engineers.reload()
                }}
                onCancel={() => setEditing(null)}
              />
            ) : (
              <div className="space-y-1 text-sm text-slate-700">
                {eng.phone_e164 && <p>{phone(eng.phone_e164)}</p>}
                <p>
                  <span className="text-slate-500">Can do: </span>
                  {eng.service_ids.map((id) => names.get(id) ?? 'unknown').join(', ') || 'nothing yet'}
                </p>
                <p>
                  <span className="text-slate-500">Hours: </span>
                  {eng.hours.length
                    ? eng.hours.map((h) => `${WEEKDAYS[h.weekday].slice(0, 3)} ${hhmm(h.starts_at)}-${hhmm(h.ends_at)}`).join(' · ')
                    : 'none set'}
                </p>
              </div>
            )}
          </Card>
        ))}
        {canEdit && services.data && (
          <Card title="Add an engineer">
            <EngineerForm key={engineers.data?.length} services={services.data} onDone={() => engineers.reload()} />
          </Card>
        )}
      </div>
    </>
  )
}
