import { shallowRef } from 'vue'
import { api, ApiError } from './api'

export type Role = 'customer' | 'staff' | 'admin'
type User = { id: string; display_name: string; role: Role }

export const user = shallowRef<User | null>(null)
let loaded = false

export const roleHome: Record<Role, string> = { customer: '/', staff: '/staff', admin: '/admin' }
export const roleName: Record<Role, string> = { customer: '顾客', staff: '客服', admin: '管理员' }

export async function restoreSession() {
  if (loaded) return
  try {
    user.value = (await api<{ user: User }>('/auth/me')).user
    loaded = true
  } catch (error) {
    if (error instanceof ApiError && error.status === 401) clearSession()
  }
}

async function csrfHeaders() {
  const { csrf_token } = await api<{ csrf_token: string }>('/auth/csrf')
  return { 'X-CSRF-Token': csrf_token }
}

export async function write<T>(path: string, method: 'POST' | 'PATCH' | 'PUT' | 'DELETE', values?: object) {
  return api<T>(path, {
    method,
    headers: await csrfHeaders(),
    body: values instanceof FormData ? values : values === undefined ? undefined : JSON.stringify(values),
  })
}

export async function signIn(loginName: string, password: string) {
  const result = await api<{ user: User }>('/auth/login', {
    method: 'POST',
    headers: await csrfHeaders(),
    body: JSON.stringify({ login_name: loginName, password }),
  })
  user.value = result.user
  loaded = true
  return result.user
}

export function clearSession() {
  user.value = null
  loaded = true
}

export async function signOut() {
  await api('/auth/logout', { method: 'POST', headers: await csrfHeaders() })
  clearSession()
}
