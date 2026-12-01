import type { ReactNode } from 'react'
import { AuthProvider, useAuth } from './auth'
import Layout from './components/Layout'
import { Spinner } from './components/ui'
import { match, usePath } from './lib/router'
import Bookings from './pages/Bookings'
import BusinessSettings from './pages/BusinessSettings'
import CallDetail from './pages/CallDetail'
import Callbacks from './pages/Callbacks'
import Calls from './pages/Calls'
import Coverage from './pages/Coverage'
import Engineers from './pages/Engineers'
import Leads from './pages/Leads'
import Knowledge from './pages/Knowledge'
import Login from './pages/Login'
import Services from './pages/Services'
import Today from './pages/Today'

function route(path: string): ReactNode {
  const call = match('/calls/:id', path)
  if (call) return <CallDetail id={call.id} />
  switch (path.split('?')[0]) {
    case '/':
      return <Today />
    case '/calls':
      return <Calls />
    case '/bookings':
      return <Bookings />
    case '/callbacks':
      return <Callbacks />
    case '/leads':
      return <Leads />
    case '/settings/business':
      return <BusinessSettings />
    case '/settings/services':
      return <Services />
    case '/settings/engineers':
      return <Engineers />
    case '/settings/knowledge':
      return <Knowledge />
    case '/settings/coverage':
      return <Coverage />
    default:
      return <p className="text-slate-600">Page not found.</p>
  }
}

function Shell() {
  const { me, loading } = useAuth()
  const path = usePath()
  if (loading) return <Spinner />
  if (!me) return <Login />
  return (
    <Layout path={path}>
      {/* key: each page starts fresh when the route changes */}
      <div key={path}>{route(path)}</div>
    </Layout>
  )
}

export default function App() {
  return (
    <AuthProvider>
      <Shell />
    </AuthProvider>
  )
}
