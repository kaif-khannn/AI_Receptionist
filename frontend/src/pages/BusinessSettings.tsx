import { useState, type FormEvent } from 'react'
import { useAuth } from '../auth'
import { Button, Card, ErrorBanner, Field, Input, Notice, PageHeader, Select, Spinner } from '../components/ui'
import { errorMessage, patch, put } from '../lib/api'
import { WEEKDAYS, hhmm, phone } from '../lib/format'
import type { Business, OpeningHours } from '../lib/types'
import { useApi } from '../lib/useApi'

const PROFILE_FIELDS = [
  ['company_name', 'Company name (as callers hear it)'],
  ['phone_e164', 'Main phone number'],
  ['email', 'Email for alerts and reports'],
  ['website', 'Website'],
  ['address_line1', 'Address line 1'],
  ['address_line2', 'Address line 2'],
  ['town', 'Town'],
  ['postcode', 'Postcode'],
  ['transfer_number_e164', 'Transfer number (live calls go here)'],
  ['fallback_number_e164', 'Fallback number (when the AI is off)'],
  ['gas_safe_number', 'Gas Safe number'],
] as const

type ProfileKey = (typeof PROFILE_FIELDS)[number][0]
const PHONES: ProfileKey[] = ['phone_e164', 'transfer_number_e164', 'fallback_number_e164']

function Profile({ business, onSaved, canEdit }: { business: Business; onSaved: (message: string) => void; canEdit: boolean }) {
  const initial = () =>
    Object.fromEntries(
      PROFILE_FIELDS.map(([key]) => {
        const value = business[key] ?? ''
        return [key, PHONES.includes(key) && value ? phone(value) : value]
      }),
    ) as Record<ProfileKey, string>
  const [form, setForm] = useState(initial)
  const [policy, setPolicy] = useState(business.emergency_policy)
  const [error, setError] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)

  async function save(e: FormEvent) {
    e.preventDefault()
    setBusy(true)
    setError(null)
    try {
      const changes: Record<string, string | null> = {}
      for (const [key] of PROFILE_FIELDS) {
        const before = initial()[key]
        if (form[key] !== before) changes[key] = form[key].trim() || null
      }
      if (policy !== business.emergency_policy) changes.emergency_policy = policy
      if (Object.keys(changes).length) await patch('/api/v1/business', changes)
      onSaved('Business details saved. New calls use them straight away.')
    } catch (err) {
      setError(errorMessage(err))
    } finally {
      setBusy(false)
    }
  }

  return (
    <Card title="Business details">
      <form onSubmit={save} className="space-y-4">
        <fieldset disabled={!canEdit} className="grid gap-4 sm:grid-cols-2">
          {PROFILE_FIELDS.map(([key, text]) => (
            <Field
              key={key}
              label={text}
              hint={key === 'gas_safe_number' && !business.gas_safe_verified && business.gas_safe_number
                ? 'Awaiting verification: the AI won’t mention it until checked.'
                : undefined}
            >
              <Input value={form[key]} onChange={(e) => setForm({ ...form, [key]: e.target.value })} />
            </Field>
          ))}
          <Field label="In a gas or CO emergency, after safety advice">
            <Select value={policy} onChange={(e) => setPolicy(e.target.value as Business['emergency_policy'])}>
              <option value="callback">Send me an urgent alert to call back</option>
              <option value="transfer">Transfer the call to my transfer number</option>
            </Select>
          </Field>
        </fieldset>
        <ErrorBanner message={error} />
        {canEdit && (
          <Button type="submit" tone="primary" disabled={busy}>
            {busy ? 'Saving…' : 'Save details'}
          </Button>
        )}
      </form>
    </Card>
  )
}

function Hours({ hours, onSaved, canEdit }: { hours: OpeningHours[]; onSaved: (message: string) => void; canEdit: boolean }) {
  const [rows, setRows] = useState(() =>
    WEEKDAYS.map((_, day) => {
      const h = hours.find((x) => x.weekday === day)
      return { open: !!h, opens_at: h ? hhmm(h.opens_at) : '08:00', closes_at: h ? hhmm(h.closes_at) : '17:00' }
    }),
  )
  const [error, setError] = useState<string | null>(null)
  const split = hours.length > new Set(hours.map((h) => h.weekday)).size

  async function save() {
    setError(null)
    try {
      await put('/api/v1/business/hours', {
        hours: rows.flatMap((r, weekday) => (r.open ? [{ weekday, opens_at: r.opens_at, closes_at: r.closes_at }] : [])),
      })
      onSaved('Opening hours saved.')
    } catch (e) {
      setError(errorMessage(e))
    }
  }

  return (
    <Card title="Opening hours">
      {split && (
        <p className="mb-3 text-sm text-amber-700">
          Some days have split hours; saving here replaces them with one block per day.
        </p>
      )}
      <fieldset disabled={!canEdit} className="space-y-2">
        {rows.map((r, day) => (
          <div key={day} className="flex flex-wrap items-center gap-3 text-sm">
            <label className="flex w-32 items-center gap-2">
              <input
                type="checkbox"
                checked={r.open}
                onChange={(e) => setRows(rows.map((x, i) => (i === day ? { ...x, open: e.target.checked } : x)))}
              />
              {WEEKDAYS[day]}
            </label>
            {r.open ? (
              <>
                <input
                  type="time"
                  aria-label={`${WEEKDAYS[day]} opens`}
                  className="rounded-md px-2 py-1 ring-1 ring-slate-300"
                  value={r.opens_at}
                  onChange={(e) => setRows(rows.map((x, i) => (i === day ? { ...x, opens_at: e.target.value } : x)))}
                />
                <span>to</span>
                <input
                  type="time"
                  aria-label={`${WEEKDAYS[day]} closes`}
                  className="rounded-md px-2 py-1 ring-1 ring-slate-300"
                  value={r.closes_at}
                  onChange={(e) => setRows(rows.map((x, i) => (i === day ? { ...x, closes_at: e.target.value } : x)))}
                />
              </>
            ) : (
              <span className="text-slate-500">Closed</span>
            )}
          </div>
        ))}
      </fieldset>
      <div className="mt-4 space-y-3">
        <ErrorBanner message={error} />
        {canEdit && (
          <Button tone="primary" onClick={() => void save()}>
            Save hours
          </Button>
        )}
      </div>
    </Card>
  )
}

export default function BusinessSettings() {
  const { canEdit, refreshMe } = useAuth()
  const business = useApi<Business>('/api/v1/business')
  const [notice, setNotice] = useState<string | null>(null)
  if (business.loading && !business.data) return <Spinner />
  if (!business.data) return <ErrorBanner message={business.error} />
  const reload = (message: string) => {
    setNotice(message)
    business.reload()
    void refreshMe()
  }
  return (
    <>
      <PageHeader title="Business" />
      <div className="space-y-5">
        <Notice message={notice} />
        <Profile key={JSON.stringify(business.data)} business={business.data} onSaved={reload} canEdit={canEdit} />
        <Hours key={JSON.stringify(business.data.hours)} hours={business.data.hours} onSaved={reload} canEdit={canEdit} />
      </div>
    </>
  )
}
