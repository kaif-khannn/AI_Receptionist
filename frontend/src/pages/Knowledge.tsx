import { useState, type FormEvent } from 'react'
import { useAuth } from '../auth'
import { Badge, Button, Card, Empty, ErrorBanner, Field, Input, Notice, PageHeader, Select, Spinner, TextArea } from '../components/ui'
import { errorMessage, patch, post } from '../lib/api'
import { relative } from '../lib/format'
import { Link } from '../lib/router'
import type { KnowledgeCategory, KnowledgeEntry, KnowledgeGap, KnowledgeStatus, KnowledgeTest } from '../lib/types'
import { useApi } from '../lib/useApi'

const CATEGORIES: KnowledgeCategory[] = ['faq', 'policy', 'warranty', 'service_info', 'area', 'other']
const CATEGORY_LABEL: Record<KnowledgeCategory, string> = {
  faq: 'FAQ',
  policy: 'Policy',
  warranty: 'Warranty',
  service_info: 'Service info',
  area: 'Area',
  other: 'Other',
}
const TABS: { status: KnowledgeStatus; label: string }[] = [
  { status: 'approved', label: 'Live' },
  { status: 'draft', label: 'Waiting for approval' },
  { status: 'archived', label: 'Archived' },
]

interface Draft {
  title: string
  category: KnowledgeCategory
  content: string
}

function EntryForm({
  initial,
  submitLabel,
  onSave,
  onCancel,
}: {
  initial: Draft
  submitLabel: string
  onSave: (draft: Draft) => Promise<void>
  onCancel?: () => void
}) {
  const [form, setForm] = useState(initial)
  const [error, setError] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)

  async function submit(e: FormEvent) {
    e.preventDefault()
    setBusy(true)
    try {
      await onSave(form)
      setError(null)
    } catch (err) {
      setError(errorMessage(err))
    } finally {
      setBusy(false)
    }
  }

  return (
    <form onSubmit={submit} className="space-y-4">
      <div className="grid gap-4 sm:grid-cols-[1fr_12rem]">
        <Field label="Question" hint="As a caller would ask it.">
          <Input
            value={form.title}
            onChange={(e) => setForm({ ...form, title: e.target.value })}
            required
            minLength={3}
            maxLength={200}
            placeholder="Do I need to be home for the visit?"
          />
        </Field>
        <Field label="Type">
          <Select value={form.category} onChange={(e) => setForm({ ...form, category: e.target.value as KnowledgeCategory })}>
            {CATEGORIES.map((c) => (
              <option key={c} value={c}>
                {CATEGORY_LABEL[c]}
              </option>
            ))}
          </Select>
        </Field>
      </div>
      <Field label="Answer" hint="The AI answers only from this, in its own words. Leave prices out: they come from Services & prices.">
        <TextArea
          rows={4}
          value={form.content}
          onChange={(e) => setForm({ ...form, content: e.target.value })}
          required
          minLength={3}
          maxLength={4000}
        />
      </Field>
      <ErrorBanner message={error} />
      <div className="flex gap-2">
        <Button type="submit" tone="primary" disabled={busy}>
          {submitLabel}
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

function TestBox() {
  const [question, setQuestion] = useState('')
  const [drafts, setDrafts] = useState(false)
  const [result, setResult] = useState<KnowledgeTest | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)

  async function submit(e: FormEvent) {
    e.preventDefault()
    setBusy(true)
    try {
      setResult(await post<KnowledgeTest>('/api/v1/knowledge/test', { question, include_drafts: drafts }))
      setError(null)
    } catch (err) {
      setError(errorMessage(err))
    } finally {
      setBusy(false)
    }
  }

  return (
    <Card title="Test the AI's answer">
      <form onSubmit={submit} className="space-y-3">
        <div className="flex flex-col gap-2 sm:flex-row">
          <div className="flex-1">
            <Input
              aria-label="Test question"
              value={question}
              onChange={(e) => setQuestion(e.target.value)}
              placeholder="Ask something a caller might, e.g. is the work guaranteed?"
              required
              minLength={2}
            />
          </div>
          <Button type="submit" tone="primary" disabled={busy}>
            {busy ? 'Checking…' : 'Test'}
          </Button>
        </div>
        <label className="flex items-center gap-2 text-sm text-slate-600">
          <input type="checkbox" checked={drafts} onChange={(e) => setDrafts(e.target.checked)} />
          Also show drafts (the AI never uses them)
        </label>
      </form>
      <div className="mt-3">
        <ErrorBanner message={error} />
      </div>
      {result && (
        <div className="mt-3 space-y-2 text-sm">
          <p className={result.would_answer ? 'text-emerald-700' : 'text-amber-800'}>
            {result.would_answer
              ? 'The AI would answer from the top match below.'
              : "The AI wouldn't answer this: it would say it'll check with the team and offer a callback."}
          </p>
          {result.hits.length ? (
            <ol className="divide-y divide-slate-100 rounded-md ring-1 ring-slate-200">
              {result.hits.map((h) => (
                <li key={h.id} className="flex flex-wrap items-center justify-between gap-2 px-3 py-2">
                  <span>{h.title}</span>
                  <span className="flex items-center gap-2">
                    {h.status === 'draft' && <Badge tone="amber">Draft</Badge>}
                    <Badge tone={h.confident ? 'green' : 'slate'}>
                      {h.confident ? 'Strong match' : 'Weak match'} · {h.score.toFixed(2)}
                    </Badge>
                  </span>
                </li>
              ))}
            </ol>
          ) : (
            <p className="text-slate-500">No answers matched at all.</p>
          )}
        </div>
      )}
    </Card>
  )
}

function Gaps({ onAnswer }: { onAnswer?: (question: string) => void }) {
  const gaps = useApi<KnowledgeGap[]>('/api/v1/knowledge/gaps')
  if (gaps.loading && !gaps.data) return null
  if (gaps.error) return <ErrorBanner message={gaps.error} />
  if (!gaps.data?.length) return null
  return (
    <Card title={`Questions the AI couldn't answer (${gaps.data.length}, last 30 days)`}>
      <ul className="divide-y divide-slate-100 text-sm">
        {gaps.data.map((g, i) => (
          <li key={i} className="flex flex-wrap items-center justify-between gap-2 py-2">
            <span>“{g.question}”</span>
            <span className="flex items-center gap-3 text-slate-500">
              {relative(g.asked_at)}
              {g.call_id && (
                <Link to={`/calls/${g.call_id}`} className="text-blue-700 hover:underline">
                  Call
                </Link>
              )}
              {onAnswer && (
                <Button tone="ghost" onClick={() => onAnswer(g.question)}>
                  Write an answer
                </Button>
              )}
            </span>
          </li>
        ))}
      </ul>
    </Card>
  )
}

export default function Knowledge() {
  const { canEdit } = useAuth()
  const [tab, setTab] = useState<KnowledgeStatus>('approved')
  const entries = useApi<KnowledgeEntry[]>(`/api/v1/knowledge?status=${tab}`)
  const [editing, setEditing] = useState<string | null>(null)
  const [newTitle, setNewTitle] = useState({ key: 0, title: '' })
  const [notice, setNotice] = useState<string | null>(null)
  const [error, setError] = useState<string | null>(null)

  async function run(action: () => Promise<unknown>, done: string) {
    try {
      await action()
      setError(null)
      setNotice(done)
      entries.reload()
    } catch (e) {
      setError(errorMessage(e))
      setNotice(null)
    }
  }

  function answerGap(question: string) {
    setNewTitle((n) => ({ key: n.key + 1, title: question }))
    document.getElementById('new-answer')?.scrollIntoView({ behavior: 'smooth' })
  }

  return (
    <>
      <PageHeader title="Knowledge" />
      <p className="-mt-3 mb-5 text-sm text-slate-600">
        Answers the AI may give to general questions: warranties, policies, payment, what to expect. New and edited answers
        wait for approval; the AI only ever uses live ones. If nothing matches, it offers a callback instead of guessing.
      </p>
      <div className="space-y-5">
        <TestBox />
        <Gaps onAnswer={canEdit ? answerGap : undefined} />

        <div role="tablist" className="flex gap-1 border-b border-slate-200">
          {TABS.map((t) => (
            <button
              key={t.status}
              type="button"
              role="tab"
              aria-selected={tab === t.status}
              className={`-mb-px border-b-2 px-3 py-2 text-sm ${
                tab === t.status ? 'border-blue-600 font-medium text-blue-800' : 'border-transparent text-slate-600 hover:text-slate-900'
              }`}
              onClick={() => {
                setTab(t.status)
                setEditing(null)
              }}
            >
              {t.label}
            </button>
          ))}
        </div>

        <Notice message={notice} />
        <ErrorBanner message={error ?? entries.error} />
        {entries.loading && !entries.data ? (
          <Spinner />
        ) : !entries.data?.length ? (
          <Empty>
            {tab === 'approved' ? 'No live answers yet.' : tab === 'draft' ? 'Nothing waiting for approval.' : 'Nothing archived.'}
          </Empty>
        ) : (
          entries.data.map((entry) => (
            <Card
              key={entry.id}
              title={
                <span className="flex flex-wrap items-center gap-2">
                  {entry.title}
                  <Badge>{CATEGORY_LABEL[entry.category]}</Badge>
                  {entry.version > 1 && <Badge tone="blue">v{entry.version}</Badge>}
                  {entry.pending_draft_id && <Badge tone="amber">Edit waiting for approval</Badge>}
                  {entry.status === 'draft' && entry.replaces_id && <Badge tone="amber">Replaces the live answer</Badge>}
                </span>
              }
              action={
                canEdit &&
                editing !== entry.id &&
                entry.status !== 'archived' && (
                  <div className="flex gap-2">
                    {entry.status === 'draft' && (
                      <Button
                        tone="primary"
                        onClick={() =>
                          void run(() => post(`/api/v1/knowledge/${entry.id}/approve`), 'Approved: the AI now uses this answer.')
                        }
                      >
                        Approve
                      </Button>
                    )}
                    <Button tone="ghost" onClick={() => setEditing(entry.id)}>
                      Edit
                    </Button>
                    <Button
                      tone="danger"
                      onClick={() => {
                        const what = entry.status === 'draft' ? 'Discard this draft?' : `Stop the AI using "${entry.title}"?`
                        if (confirm(what))
                          void run(() => post(`/api/v1/knowledge/${entry.id}/archive`), entry.status === 'draft' ? 'Draft discarded.' : 'Archived.')
                      }}
                    >
                      {entry.status === 'draft' ? 'Discard' : 'Archive'}
                    </Button>
                  </div>
                )
              }
            >
              {editing === entry.id ? (
                <EntryForm
                  initial={{ title: entry.title, category: entry.category, content: entry.content }}
                  submitLabel={entry.status === 'approved' ? 'Save as draft' : 'Save draft'}
                  onCancel={() => setEditing(null)}
                  onSave={async (draft) => {
                    await patch(`/api/v1/knowledge/${entry.id}`, draft)
                    setEditing(null)
                    setError(null)
                    setNotice(
                      entry.status === 'approved'
                        ? 'Saved as a draft. The current answer stays live until you approve it under "Waiting for approval".'
                        : 'Draft saved.',
                    )
                    entries.reload()
                  }}
                />
              ) : (
                <div className="space-y-2 text-sm">
                  <p className="whitespace-pre-line text-slate-700">{entry.content}</p>
                  {entry.warnings.map((w) => (
                    <p key={w} className="rounded-md bg-amber-50 px-3 py-2 text-amber-800">
                      {w}
                    </p>
                  ))}
                  <p className="text-xs text-slate-500">
                    {entry.approved_at ? `Approved ${relative(entry.approved_at)}` : `Updated ${relative(entry.updated_at)}`}
                  </p>
                </div>
              )}
            </Card>
          ))
        )}

        {canEdit && (
          <div id="new-answer">
            <Card title="Add an answer">
              <EntryForm
                key={newTitle.key}
                initial={{ title: newTitle.title, category: 'faq', content: '' }}
                submitLabel="Save draft"
                onSave={async (draft) => {
                  await post('/api/v1/knowledge', draft)
                  setNewTitle((n) => ({ key: n.key + 1, title: '' }))
                  setError(null)
                  setNotice('Draft saved. Approve it under "Waiting for approval" to make it live.')
                  if (tab === 'draft') entries.reload()
                }}
              />
            </Card>
          </div>
        )}
      </div>
    </>
  )
}
