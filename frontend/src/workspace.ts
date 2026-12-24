import { onMounted, reactive, ref, shallowRef } from 'vue'
import { user } from './session'
import { api } from './api'

export type Page<T> = { items: T[]; next_cursor: string | null }
export type Product = {
  id: string; sku: string; name: string; category: string; brand: string | null;
  price_cents: number; stock_qty: number; status: 'active' | 'inactive'; in_stock: boolean;
  attributes?: Record<string, string>;
}
export type Shipment = {
  carrier: string; tracking_no: string; status: 'pending' | 'in_transit' | 'delivered' | 'exception';
  last_location: string | null; last_event_at: string | null; eta_at: string | null;
  delivered_at: string | null; synced_at: string;
  source: string; tracker_id?: string | null; provider_mode?: string | null; stale?: boolean;
  timeline?: { at: string; status: string | null; location: string | null }[];
}
export type Order = {
  id: string; order_no: string; status: 'processing' | 'shipped' | 'delivered' | 'cancelled';
  customer_name: string; placed_at: string; total_cents: number; shipment: Shipment | null;
  paid_cents: number | null; discount_cents: number | null; payment_verified_at: string | null;
  stripe_payment_id?: string | null;
  cancel_refund_reference?: string | null;
  cancel_refund_status: 'pending' | 'processing' | 'refunded' | 'failed' | null;
  cancel_refunded_at: string | null;
  items: { sku: string; name: string; quantity: number; unit_price_cents: number }[];
}

export const refundLabels = { pending: '待退款', processing: '退款处理中', refunded: '已全额退款', failed: '退款失败，请联系人工' }

export const labels: Record<string, string> = {
  active: '在售', inactive: '已下架', processing: '待发货', shipped: '已发货', delivered: '已送达',
  cancelled: '已取消', pending: '待揽收', in_transit: '运输中', exception: '物流异常',
  return: '售后政策', promotion: '优惠活动', delivery: '配送物流', account: '账户订单', general: '常见问题',
}
export const money = (cents: number) => new Intl.NumberFormat('zh-CN', { style: 'currency', currency: 'CNY' }).format(cents / 100)
export const dateTime = (date: string | null) => date ? new Intl.DateTimeFormat('zh-CN', {
  dateStyle: 'medium', timeStyle: 'short',
}).format(new Date(date)) : '—'
export const messageFor = (reason: unknown) => reason instanceof Error ? reason.message : '请求失败，请重试。'

export function useListing<T>(path: string, filterValues: Record<string, string> = { q: '' }) {
  const owner = user.value?.id
  const saved = window.history.state?.listing
  const restore = owner && saved?.owner === owner && saved.path === path && !Object.values(filterValues).some(Boolean)
  const filters = reactive<Record<string,string>>({ ...filterValues })
  if (restore) for (const key of Object.keys(filters)) {
    if (typeof saved.filters?.[key] === 'string') filters[key] = saved.filters[key]
  }
  const items = shallowRef<T[]>([])
  const nextCursor = ref<string | null>(null)
  const trail = ref<string[]>(restore && Array.isArray(saved.trail) ? [...saved.trail] : [''])
  const busy = ref(true)
  const error = ref('')
  let activeFilters = { ...filters }
  let generation = 0

  async function load(cursor = trail.value[trail.value.length - 1]) {
    const request = ++generation
    busy.value = true
    error.value = ''
    const query = new URLSearchParams(activeFilters)
    if (cursor) query.set('cursor', cursor)
    try {
      const result = await api<Page<T>>(`${path}?${query}`)
      if (request !== generation) return
      items.value = result.items
      nextCursor.value = result.next_cursor ?? null
    } catch (reason) {
      if (request === generation) error.value = messageFor(reason)
    } finally {
      if (request === generation) busy.value = false
    }
  }

  function remember() {
    if (!owner) return
    const listing = { path, owner, filters:{...activeFilters}, trail:[...trail.value] }
    window.history.replaceState({...window.history.state, listing},'')
  }
  async function search() {
    activeFilters = { ...filters }
    trail.value = ['']
    remember()
    await load()
  }
  function next() {
    if (!nextCursor.value || busy.value) return
    trail.value.push(nextCursor.value)
    remember()
    void load()
  }
  function previous() {
    if (trail.value.length < 2 || busy.value) return
    trail.value.pop()
    remember()
    void load()
  }

  onMounted(() => { void load() })
  function reset() {
    for (const key of Object.keys(filters)) filters[key] = ''
    void search()
  }
  return { filters, items, busy, error, nextCursor, trail, load, search, next, previous, reset }
}
