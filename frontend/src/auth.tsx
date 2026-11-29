import { createContext, useCallback, useContext, useEffect, useMemo, useState, type ReactNode } from 'react'
import { ApiError, get, post, setSignedOutHandler } from './lib/api'
import type { Me } from './lib/types'

interface AuthState {
  me: Me | null
  loading: boolean
  login: (email: string, password: string) => Promise<void>
  signup: (body: { company_name: string; full_name: string; email: string; password: string }) => Promise<void>
  logout: () => Promise<void>
  refreshMe: () => Promise<void>
  canEdit: boolean // owner or manager
  isOwner: boolean
}

const AuthContext = createContext<AuthState | null>(null)

export function AuthProvider({ children }: { children: ReactNode }) {
  const [me, setMe] = useState<Me | null>(null)
  const [loading, setLoading] = useState(true)

  const refreshMe = useCallback(async () => {
    try {
      setMe(await get<Me>('/api/v1/me'))
    } catch (e) {
      if (e instanceof ApiError && e.status === 401) setMe(null)
      else throw e
    }
  }, [])

  useEffect(() => {
    setSignedOutHandler(() => setMe(null))
    refreshMe()
      .catch(() => setMe(null))
      .finally(() => setLoading(false))
  }, [refreshMe])

  const value = useMemo<AuthState>(
    () => ({
      me,
      loading,
      refreshMe,
      login: async (email, password) => {
        await post('/api/v1/auth/login', { email, password })
        await refreshMe()
      },
      signup: async (body) => {
        await post('/api/v1/auth/signup', body)
        await refreshMe()
      },
      logout: async () => {
        await post('/api/v1/auth/logout').catch(() => undefined)
        setMe(null)
      },
      canEdit: me?.user.role === 'owner' || me?.user.role === 'manager',
      isOwner: me?.user.role === 'owner',
    }),
    [me, loading, refreshMe],
  )
  return <AuthContext.Provider value={value}>{children}</AuthContext.Provider>
}

export function useAuth(): AuthState {
  const value = useContext(AuthContext)
  if (!value) throw new Error('useAuth must be used inside AuthProvider')
  return value
}
