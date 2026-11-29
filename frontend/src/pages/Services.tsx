import { useState, type FormEvent } from 'react'
import { useAuth } from '../auth'
import { Badge, Button, Card, Empty, ErrorBanner, Field, Input, PageHeader, Select, Spinner, TextArea } from '../components/ui'
import { del, errorMessage, patch, post } from '../lib/api'
import { label } from '../lib/format'
import type { Package, PriceType, Service, ServiceCategory } from '../lib/types'
import { useApi } from '../lib/useApi'

const CATEGORIES: ServiceCategory[] = [
  'boiler_servicing',
  'boiler_repair',
  'boiler_installation',
  'heating',
  'air_conditioning',
  'other',
]

function NewService({ onDone }: { onDone: () => void }) {
  const [form, setForm] = useState({ name: '', category: 'boiler_servicing', description: '', duration: '60' })
  const [error, setError] = useState<string | null>(null)

  async function submit(e: FormEvent) {
    e.preventDefault()
    try {
      await post('/api/v1/services', {
        name: form.name,
        category: form.category,
        description: form.description || null,
        default_duration_min: Number(form.duration),
      })
      setForm({ name: '', category: 'boiler_servicing', description: '', duration: '60' })
      setError(null)
      onDone()
    } catch (err) {
      setError(errorMessage(err))
    }
  }

  return (
    <Card title="Add a service">
      <form onSubmit={submit} className="grid gap-4 sm:grid-cols-2">
        <Field label="Name">
          <Input value={form.name} onChange={(e) => setForm({ ...form, name: e.target.value })} required placeholder="Boiler service" />
        </Field>
        <Field label="Category">
          <Select value={form.category} onChange={(e) => setForm({ ...form, category: e.target.value })}>
            {CATEGORIES.map((c) => (
              <option key={c} value={c}>
                {label(c)}
              </option>
            ))}
          </Select>
        </Field>
        <Field label="Description" hint="The AI uses this to match what callers ask for, e.g. mention 'combi'.">
          <TextArea value={form.description} onChange={(e) => setForm({ ...form, description: e.target.value })} />
        </Field>
        <Field label="Typical job length (minutes)" hint="Used for booking slots.">
          <Input type="number" min={15} max={1440} step={15} value={form.duration} onChange={(e) => setForm({ ...form, duration: e.target.value })} required />
        </Field>
        <div className="sm:col-span-2">
          <ErrorBanner message={error} />
          <Button type="submit" tone="primary" className="mt-2">
            Add service
          </Button>
        </div>
      </form>
    </Card>
  )
}

function NewPackage({ serviceId, onDone }: { serviceId: string; onDone: () => void }) {
  const [open, setOpen] = useState(false)
  const [form, setForm] = useState({ name: '', priceType: 'fixed' as PriceType, price: '', features: '' })
  const [error, setError] = useState<string | null>(null)

  async function submit(e: FormEvent) {
    e.preventDefault()
    try {
      await post('/api/v1/packages', {
        service_id: serviceId,
        name: form.name,
        price_type: form.priceType,
        price_minor: form.priceType === 'quote' ? null : Math.round(Number(form.price) * 100),
        features: form.features
          .split('\n')
          .map((f) => f.trim())
          .filter(Boolean)
          .map((f) => (f.startsWith('-') ? { feature: f.slice(1).trim(), included: false } : { feature: f, included: true })),
      })
      setOpen(false)
      setForm({ name: '', priceType: 'fixed', price: '', features: '' })
      setError(null)
      onDone()
    } catch (err) {
      setError(errorMessage(err))
    }
  }

  if (!open) {
    return (
      <Button tone="ghost" onClick={() => setOpen(true)}>
        + Add a price option
      </Button>
    )
  }
  return (
    <form onSubmit={submit} className="mt-2 grid gap-3 rounded-md bg-slate-50 p-3 sm:grid-cols-3">
      <Field label="Option name">
        <Input value={form.name} onChange={(e) => setForm({ ...form, name: e.target.value })} required placeholder="Standard" />
      </Field>
      <Field label="Price type">
        <Select value={form.priceType} onChange={(e) => setForm({ ...form, priceType: e.target.value as PriceType })}>
          <option value="fixed">Fixed price</option>
          <option value="from">From (starting price)</option>
          <option value="quote">Quote only (no figure)</option>
        </Select>
      </Field>
      {form.priceType !== 'quote' && (
        <Field label="Price (£)">
          <Input type="number" min={0} step="0.01" value={form.price} onChange={(e) => setForm({ ...form, price: e.target.value })} required />
        </Field>
      )}
      <div className="sm:col-span-3">
        <Field label="What's included" hint="One per line. Start a line with '-' for something not included.">
          <TextArea value={form.features} onChange={(e) => setForm({ ...form, features: e.target.value })} />
        </Field>
      </div>
      <div className="flex gap-2 sm:col-span-3">
        <Button type="submit" tone="primary">
          Save option
        </Button>
        <Button tone="ghost" onClick={() => setOpen(false)}>
          Cancel
        </Button>
      </div>
      <div className="sm:col-span-3">
        <ErrorBanner message={error} />
      </div>
    </form>
  )
}

export default function Services() {
  const { canEdit } = useAuth()
  const services = useApi<Service[]>('/api/v1/services')
  const packages = useApi<Package[]>('/api/v1/packages')
  const [error, setError] = useState<string | null>(null)
  const reload = () => {
    services.reload()
    packages.reload()
  }

  async function run(action: () => Promise<unknown>) {
    try {
      await action()
      setError(null)
      reload()
    } catch (e) {
      setError(errorMessage(e))
    }
  }

  if ((services.loading && !services.data) || (packages.loading && !packages.data)) return <Spinner />
  return (
    <>
      <PageHeader title="Services & prices" />
      <p className="-mt-3 mb-5 text-sm text-slate-600">
        The AI only quotes what's here, exactly as written. Switched-off services and options are never mentioned.
      </p>
      <div className="space-y-5">
        <ErrorBanner message={error ?? services.error ?? packages.error} />
        {!services.data?.length && <Empty>No services yet. Add your first one below.</Empty>}
        {services.data?.map((s) => (
          <Card
            key={s.id}
            title={
              <span className="flex items-center gap-2">
                {s.name} {!s.active && <Badge>Off</Badge>}
              </span>
            }
            action={
              canEdit && (
                <div className="flex gap-2">
                  <Button tone="ghost" onClick={() => void run(() => patch(`/api/v1/services/${s.id}`, { active: !s.active }))}>
                    {s.active ? 'Switch off' : 'Switch on'}
                  </Button>
                  <Button
                    tone="danger"
                    onClick={() => {
                      if (confirm(`Delete ${s.name}?`)) void run(() => del(`/api/v1/services/${s.id}`))
                    }}
                  >
                    Delete
                  </Button>
                </div>
              )
            }
          >
            <p className="text-sm text-slate-600">
              {label(s.category)} · {s.default_duration_min} min{s.description ? ` · ${s.description}` : ''}
            </p>
            <ul className="mt-3 divide-y divide-slate-100">
              {packages.data
                ?.filter((p) => p.service_id === s.id)
                .map((p) => (
                  <li key={p.id} className="flex flex-wrap items-start justify-between gap-3 py-2.5 text-sm">
                    <div>
                      <p className="font-medium">
                        {p.name} · {p.price_display} {!p.active && <Badge>Off</Badge>}
                      </p>
                      {p.features.some((f) => f.included) && (
                        <p className="text-slate-600">
                          Includes: {p.features.filter((f) => f.included).map((f) => f.feature).join(' · ')}
                        </p>
                      )}
                      {p.features.some((f) => !f.included) && (
                        <p className="text-slate-500">
                          Not included:{' '}
                          {p.features
                            .filter((f) => !f.included)
                            .map((f) => f.feature + (f.conditions ? ` (${f.conditions})` : ''))
                            .join(' · ')}
                        </p>
                      )}
                    </div>
                    {canEdit && (
                      <div className="flex gap-2">
                        <Button tone="ghost" onClick={() => void run(() => patch(`/api/v1/packages/${p.id}`, { active: !p.active }))}>
                          {p.active ? 'Switch off' : 'Switch on'}
                        </Button>
                        <Button tone="ghost" onClick={() => void run(() => del(`/api/v1/packages/${p.id}`))}>
                          Delete
                        </Button>
                      </div>
                    )}
                  </li>
                ))}
            </ul>
            {canEdit && <NewPackage serviceId={s.id} onDone={reload} />}
          </Card>
        ))}
        {canEdit && <NewService onDone={reload} />}
      </div>
    </>
  )
}
