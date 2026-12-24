import { shallowRef } from 'vue'
import { api, ApiError } from './api'
import { notify, pendingWrites } from './experience'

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
  pendingWrites.value++
  try {
    const result = await api<T>(path, {
      method,
      headers: await csrfHeaders(),
      body: values instanceof FormData ? values : values === undefined ? undefined : JSON.stringify(values),
    })
    if (path.endsWith('/feedback')) notify('感谢反馈')
    else if (path.startsWith('/customer/preferences')) notify(method === 'DELETE' ? '偏好已删除' : '偏好设置已更新')
    else if (path.endsWith('/replies')) notify('消息已发送')
    else if (path.endsWith('/return-actions') || path.endsWith('/return-shipment')) notify('售后进度已更新')
    else if (path.startsWith('/admin/orders')) notify('订单信息已更新')
    else if (path.startsWith('/admin/products')) notify('商品信息已保存')
    else if (path.endsWith('/publish')) notify('版本已发布')
    return result
  } catch (reason) {
    if (reason instanceof ApiError && reason.status === 0) notify('连接中断，请核对提交结果后再重试。',true)
    else if (!(reason instanceof ApiError && reason.status === 401)) notify('提交未完成，请查看页面提示。',true)
    throw reason
  } finally { pendingWrites.value-- }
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
