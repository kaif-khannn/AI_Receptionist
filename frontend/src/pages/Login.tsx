import { useState, type FormEvent } from 'react'
import { useAuth } from '../auth'
import { Button, ErrorBanner, Field, Input } from '../components/ui'
import { errorMessage } from '../lib/api'

export default function Login() {
  const { login, signup } = useAuth()
  const [mode, setMode] = useState<'login' | 'signup'>('login')
  const [form, setForm] = useState({ company_name: '', full_name: '', email: '', password: '' })
  const [error, setError] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)
  const set = (key: keyof typeof form) => (e: { target: { value: string } }) =>
    setForm({ ...form, [key]: e.target.value })

  async function submit(e: FormEvent) {
    e.preventDefault()
    setBusy(true)
    setError(null)
    try {
      if (mode === 'login') await login(form.email, form.password)
      else await signup(form)
    } catch (err) {
      setError(errorMessage(err))
    } finally {
      setBusy(false)
    }
  }

  return (
    <main className="flex min-h-screen items-center justify-center bg-slate-50 px-4">
      <div className="w-full max-w-sm">
        <h1 className="text-center text-2xl font-semibold text-slate-900">AI Receptionist</h1>
        <p className="mt-1 text-center text-sm text-slate-500">
          {mode === 'login' ? 'Sign in to your dashboard' : 'Set up your business'}
        </p>
        <form onSubmit={submit} className="mt-6 space-y-4 rounded-lg bg-white p-6 ring-1 ring-slate-200">
          {mode === 'signup' && (
            <>
              <Field label="Company name">
                <Input value={form.company_name} onChange={set('company_name')} required minLength={2} />
              </Field>
              <Field label="Your name">
                <Input value={form.full_name} onChange={set('full_name')} required autoComplete="name" />
              </Field>
            </>
          )}
          <Field label="Email">
            <Input type="email" value={form.email} onChange={set('email')} required autoComplete="email" />
          </Field>
          <Field label="Password" hint={mode === 'signup' ? 'At least 12 characters.' : undefined}>
            <Input
              type="password"
              value={form.password}
              onChange={set('password')}
              required
              minLength={mode === 'signup' ? 12 : 1}
              autoComplete={mode === 'login' ? 'current-password' : 'new-password'}
            />
          </Field>
          <ErrorBanner message={error} />
          <Button type="submit" tone="primary" className="w-full" disabled={busy}>
            {busy ? 'Please wait…' : mode === 'login' ? 'Sign in' : 'Create account'}
          </Button>
        </form>
        <p className="mt-4 text-center text-sm text-slate-600">
          {mode === 'login' ? 'New business? ' : 'Already set up? '}
          <button
            type="button"
            className="font-medium text-blue-700 hover:underline"
            onClick={() => {
              setMode(mode === 'login' ? 'signup' : 'login')
              setError(null)
            }}
          >
            {mode === 'login' ? 'Create an account' : 'Sign in'}
          </button>
        </p>
      </div>
    </main>
  )
}
