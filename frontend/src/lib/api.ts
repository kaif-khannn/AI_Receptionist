// API client. Auth is httpOnly cookies set by the backend; the browser sends them.
// On a 401 the access token is refreshed once and the request retried.

export class ApiError extends Error {
  readonly status: number
  readonly code: string
  readonly details: unknown

  constructor(status: number, code: string, message: string, details?: unknown) {
    super(message)
    this.status = status
    this.code = code
    this.details = details
  }
}

type Method = 'GET' | 'POST' | 'PUT' | 'PATCH' | 'DELETE'

let refreshing: Promise<boolean> | null = null
let onSignedOut: (() => void) | null = null

/** Called when the session can't be refreshed (e.g. expired after 30 days). */
export function setSignedOutHandler(handler: () => void): void {
  onSignedOut = handler
}

async function refresh(): Promise<boolean> {
  // One refresh at a time: parallel 401s all wait for the same attempt.
  refreshing ??= fetch('/api/v1/auth/refresh', { method: 'POST', credentials: 'include' })
    .then((r) => r.ok)
    .catch(() => false)
    .finally(() => {
      refreshing = null
    })
  return refreshing
}

async function send(method: Method, path: string, body?: unknown): Promise<Response> {
  return fetch(path, {
    method,
    credentials: 'include',
    headers: body === undefined ? undefined : { 'Content-Type': 'application/json' },
    body: body === undefined ? undefined : JSON.stringify(body),
  })
}

export async function api<T>(method: Method, path: string, body?: unknown): Promise<T> {
  let response = await send(method, path, body)
  if (response.status === 401 && !path.startsWith('/api/v1/auth/')) {
    if (await refresh()) {
      response = await send(method, path, body)
    } else {
      onSignedOut?.()
    }
  }
  if (response.status === 204) return undefined as T
  const data: unknown = await response.json().catch(() => null)
  if (!response.ok) {
    const error = (data as { error?: { code?: string; message?: string; details?: unknown } })
      ?.error
    throw new ApiError(
      response.status,
      error?.code ?? 'error',
      error?.message ?? `Request failed (${response.status})`,
      error?.details,
    )
  }
  return data as T
}

export const get = <T>(path: string) => api<T>('GET', path)
export const post = <T>(path: string, body?: unknown) => api<T>('POST', path, body ?? {})
export const put = <T>(path: string, body: unknown) => api<T>('PUT', path, body)
export const patch = <T>(path: string, body: unknown) => api<T>('PATCH', path, body)
export const del = (path: string) => api<void>('DELETE', path)

/** A friendly message for any thrown value, including field errors from the API. */
export function errorMessage(error: unknown): string {
  if (error instanceof ApiError) {
    if (error.code === 'validation_error' && Array.isArray(error.details)) {
      const fields = (error.details as { loc?: unknown[]; msg?: string }[])
        .map((d) => `${String(d.loc?.at(-1) ?? 'field')}: ${d.msg ?? 'invalid'}`)
        .join('; ')
      return fields || error.message
    }
    return error.message
  }
  return error instanceof Error ? error.message : 'Something went wrong'
}
