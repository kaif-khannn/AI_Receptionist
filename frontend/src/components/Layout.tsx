import { useState, type ReactNode } from 'react'
import { useAuth } from '../auth'
import { Link } from '../lib/router'

const MAIN = [
  { to: '/', label: 'Today' },
  { to: '/calls', label: 'Calls' },
  { to: '/bookings', label: 'Bookings' },
  { to: '/callbacks', label: 'Callbacks' },
  { to: '/leads', label: 'Leads' },
]
const SETUP = [
  { to: '/settings/business', label: 'Business' },
  { to: '/settings/services', label: 'Services & prices' },
  { to: '/settings/engineers', label: 'Engineers' },
  { to: '/settings/coverage', label: 'Coverage' },
  { to: '/settings/knowledge', label: 'Knowledge' },
]

function NavItem({ to, label, path }: { to: string; label: string; path: string }) {
  const active = to === '/' ? path === '/' : path === to || path.startsWith(to + '/')
  return (
    <Link
      to={to}
      aria-current={active ? 'page' : undefined}
      className={`block rounded-md px-3 py-1.5 text-sm ${
        active ? 'bg-blue-50 font-medium text-blue-800' : 'text-slate-700 hover:bg-slate-100'
      }`}
    >
      {label}
    </Link>
  )
}

export default function Layout({ path, children }: { path: string; children: ReactNode }) {
  const { me, logout } = useAuth()
  const [open, setOpen] = useState(false)
  const nav = (
    <nav className="space-y-6" onClick={() => setOpen(false)}>
      <div className="space-y-0.5">
        {MAIN.map((item) => (
          <NavItem key={item.to} path={path} {...item} />
        ))}
      </div>
      <div>
        <p className="mb-1 px-3 text-xs font-semibold tracking-wide text-slate-400 uppercase">Setup</p>
        <div className="space-y-0.5">
          {SETUP.map((item) => (
            <NavItem key={item.to} path={path} {...item} />
          ))}
        </div>
      </div>
    </nav>
  )

  return (
    <div className="min-h-screen bg-slate-50 text-slate-900">
      <header className="sticky top-0 z-20 flex h-14 items-center gap-3 border-b border-slate-200 bg-white px-4">
        <button
          type="button"
          className="rounded-md p-1.5 text-slate-600 hover:bg-slate-100 md:hidden"
          aria-label="Menu"
          aria-expanded={open}
          onClick={() => setOpen(!open)}
        >
          <svg width="20" height="20" viewBox="0 0 20 20" fill="currentColor" aria-hidden>
            <rect x="2" y="4" width="16" height="2" rx="1" />
            <rect x="2" y="9" width="16" height="2" rx="1" />
            <rect x="2" y="14" width="16" height="2" rx="1" />
          </svg>
        </button>
        <span className="truncate font-semibold">{me?.tenant.name}</span>
        <span
          className={`hidden rounded px-1.5 py-0.5 text-xs font-medium sm:inline ${
            me?.tenant.ai_enabled ? 'bg-emerald-50 text-emerald-700' : 'bg-amber-50 text-amber-800'
          }`}
        >
          {me?.tenant.ai_enabled ? 'AI answering' : 'AI off: calls forwarded'}
        </span>
        <div className="ml-auto flex items-center gap-3 text-sm">
          <span className="hidden text-slate-500 sm:inline">{me?.user.full_name}</span>
          <button type="button" className="text-slate-600 hover:text-slate-900" onClick={() => void logout()}>
            Sign out
          </button>
        </div>
      </header>
      <div className="mx-auto flex max-w-7xl">
        <aside className="hidden w-56 shrink-0 p-4 md:block">{nav}</aside>
        {open && (
          <div className="fixed inset-0 top-14 z-10 bg-white p-4 md:hidden">{nav}</div>
        )}
        <main className="min-w-0 flex-1 p-4 md:p-6">{children}</main>
      </div>
    </div>
  )
}
