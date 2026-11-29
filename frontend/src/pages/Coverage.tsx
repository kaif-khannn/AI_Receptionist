import { useState, type FormEvent } from 'react'
import { useAuth } from '../auth'
import { Badge, Button, Card, ErrorBanner, Field, Input, Notice, PageHeader, Spinner, TextArea } from '../components/ui'
import { errorMessage, post, put } from '../lib/api'
import { useApi } from '../lib/useApi'

export default function Coverage() {
  const areas = useApi<{ prefixes: string[] }>('/api/v1/service-areas')
  if (areas.loading && !areas.data) return <Spinner />
  if (!areas.data) return <ErrorBanner message={areas.error} />
  return <CoverageForm prefixes={areas.data.prefixes} onSaved={areas.reload} />
}

function CoverageForm({ prefixes, onSaved }: { prefixes: string[]; onSaved: () => void }) {
  const { canEdit } = useAuth()
  const [text, setText] = useState(prefixes.join(', '))
  const [error, setError] = useState<string | null>(null)
  const [notice, setNotice] = useState<string | null>(null)
  const [postcode, setPostcode] = useState('')
  const [check, setCheck] = useState<{ postcode: string; covered: boolean } | null>(null)

  async function save() {
    setError(null)
    setNotice(null)
    try {
      const prefixes = text.split(/[\s,;]+/).map((p) => p.trim()).filter(Boolean)
      await put('/api/v1/service-areas', { prefixes })
      setNotice('Coverage saved.')
      onSaved()
    } catch (e) {
      setError(errorMessage(e))
    }
  }

  async function test(e: FormEvent) {
    e.preventDefault()
    setError(null)
    try {
      setCheck(await post('/api/v1/service-areas/check', { postcode }))
    } catch (err) {
      setCheck(null)
      setError(errorMessage(err))
    }
  }

  return (
    <>
      <PageHeader title="Coverage" />
      <div className="space-y-5">
        <Card title="Postcode areas you cover">
          <Field
            label="Areas and districts"
            hint="Separate with commas or spaces. An area (e.g. M) covers all of it; a district (e.g. M1, SW1A) covers just that part."
          >
            <TextArea value={text} onChange={(e) => setText(e.target.value)} disabled={!canEdit} rows={4} />
          </Field>
          <div className="mt-4 space-y-3">
            <ErrorBanner message={error} />
            <Notice message={notice} />
            {canEdit && (
              <Button tone="primary" onClick={() => void save()}>
                Save coverage
              </Button>
            )}
          </div>
        </Card>
        <Card title="Check a postcode">
          <form onSubmit={test} className="flex flex-wrap items-end gap-3">
            <div className="w-48">
              <Field label="Postcode">
                <Input value={postcode} onChange={(e) => setPostcode(e.target.value)} placeholder="SW1A 1AA" required />
              </Field>
            </div>
            <Button type="submit">Check</Button>
            {check && (
              <Badge tone={check.covered ? 'green' : 'amber'}>
                {check.postcode}: {check.covered ? 'covered' : 'not covered'}
              </Badge>
            )}
          </form>
        </Card>
      </div>
    </>
  )
}
