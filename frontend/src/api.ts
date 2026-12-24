import { notify } from './experience'

export class ApiError extends Error {
  constructor(public status: number, message: string, public code?: string, public details?: Record<string, unknown>) {
    super(message)
  }
}

export async function api<T>(path: string, init: RequestInit = {}): Promise<T> {
  const headers = new Headers(init.headers)
  headers.set('Accept', 'application/json')
  if (init.body && !(init.body instanceof FormData)) headers.set('Content-Type', 'application/json')
  let response: Response
  try {
    response = await fetch(`/api/v1${path}`, { ...init, headers, credentials: 'same-origin' })
  } catch {
    throw new ApiError(0, '无法连接服务，请稍后再试。')
  }
  if (response.status === 204) return undefined as T
  const data = await response.json().catch(() => null)
  if (!response.ok || data === null) {
    if (response.status === 401 && !path.startsWith('/auth/')) {
      notify('登录已过期，请重新登录。',true)
      window.dispatchEvent(new Event('session-expired'))
    }
    throw new ApiError(response.status, data?.error?.message ?? '服务暂不可用，请稍后再试。',
      data?.error?.code, data?.error?.details)
  }
  return data as T
}
