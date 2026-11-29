import { useEffect, useState } from 'react'
import { Badge, Button, Card, Empty, ErrorBanner, PageHeader, Spinner } from '../components/ui'
import { errorMessage, get } from '../lib/api'
import { dateTime, duration, phone } from '../lib/format'
import { outcome } from '../lib/labels'
import { navigate } from '../lib/router'
import type { CallSummary } from '../lib/types'

const PAGE = 25

export default function Calls() {
  const [calls, setCalls] = useState<CallSummary[]>([])
  const [more, setMore] = useState(true)
  const [loading, setLoading] = useState(false)
  const [error, setError] = useState<string | null>(null)

  async function load(before?: string) {
    setLoading(true)
    try {
      const query = `?limit=${PAGE}` + (before ? `&before=${encodeURIComponent(before)}` : '')
      const page = await get<CallSummary[]>(`/api/v1/calls${query}`)
      setCalls((prev) => (before ? [...prev, ...page] : page))
      setMore(page.length === PAGE)
      setError(null)
    } catch (e) {
      setError(errorMessage(e))
    } finally {
      setLoading(false)
    }
  }

  useEffect(() => {
    void load()
  }, [])

  return (
    <>
      <PageHeader title="Calls" />
      <Card>
        <ErrorBanner message={error} />
        {loading && !calls.length ? (
          <Spinner />
        ) : !calls.length ? (
          <Empty>No calls yet. They appear here as soon as the AI answers one.</Empty>
        ) : (
          <div className="-mx-4 overflow-x-auto">
            <table className="w-full min-w-[560px] text-left text-sm">
              <thead className="text-xs text-slate-500 uppercase">
                <tr>
                  <th className="px-4 py-2 font-medium">When</th>
                  <th className="px-4 py-2 font-medium">Caller</th>
                  <th className="px-4 py-2 font-medium">Length</th>
                  <th className="px-4 py-2 font-medium">Outcome</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-100">
                {calls.map((c) => {
                  const o = outcome(c.outcome)
                  return (
                    <tr
                      key={c.id}
                      className="cursor-pointer hover:bg-slate-50"
                      onClick={() => navigate(`/calls/${c.id}`)}
                    >
                      <td className="px-4 py-2.5 whitespace-nowrap">{dateTime(c.started_at)}</td>
                      <td className="px-4 py-2.5">
                        <span className="font-medium">{c.contact_name || phone(c.caller_e164)}</span>
                        {c.contact_name && <span className="text-slate-500"> · {phone(c.caller_e164)}</span>}
                      </td>
                      <td className="px-4 py-2.5 text-slate-600">{duration(c.duration_s)}</td>
                      <td className="px-4 py-2.5">
                        <Badge tone={o.tone}>{o.label}</Badge>
                      </td>
                    </tr>
                  )
                })}
              </tbody>
            </table>
          </div>
        )}
        {more && calls.length > 0 && (
          <div className="mt-4 text-center">
            <Button onClick={() => void load(calls.at(-1)?.started_at)} disabled={loading}>
              {loading ? 'Loading…' : 'Load more'}
            </Button>
          </div>
        )}
      </Card>
    </>
  )
}
