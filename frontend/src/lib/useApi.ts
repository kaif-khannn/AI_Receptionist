import { useCallback, useEffect, useRef, useState } from 'react'
import { errorMessage, get } from './api'

export interface Query<T> {
  data: T | undefined
  error: string | null
  loading: boolean
  reload: () => void
}

/** GET a path and keep the result; reload() fetches again. Ignores stale responses. */
export function useApi<T>(path: string | null): Query<T> {
  const [data, setData] = useState<T>()
  const [error, setError] = useState<string | null>(null)
  const [loading, setLoading] = useState(path !== null)
  const [tick, setTick] = useState(0)
  const latest = useRef(0)

  useEffect(() => {
    if (path === null) return
    const request = ++latest.current
    setLoading(true)
    get<T>(path)
      .then((result) => {
        if (request === latest.current) {
          setData(result)
          setError(null)
        }
      })
      .catch((e: unknown) => {
        if (request === latest.current) setError(errorMessage(e))
      })
      .finally(() => {
        if (request === latest.current) setLoading(false)
      })
  }, [path, tick])

  const reload = useCallback(() => setTick((t) => t + 1), [])
  return { data, error, loading, reload }
}
