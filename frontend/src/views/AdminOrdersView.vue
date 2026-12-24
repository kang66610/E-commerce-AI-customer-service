<script setup lang="ts">
import { askConfirm } from '../experience'
import EmptyResult from '../components/EmptyResult.vue'
import LoadingShape from '../components/LoadingShape.vue'
import { computed, reactive, ref } from 'vue'
import { api } from '../api'
import { write } from '../session'
import { dateTime, labels, refundLabels, messageFor, money, useListing, type Order, type Page, type Product, type Shipment } from '../workspace'

type Buyer = { id: string; login_name: string; display_name: string }
const listing = useListing<Order>('/admin/orders', { q: '', status: '' })
const { filters, items, busy, error, nextCursor, trail } = listing
const selection = ref<Order | 'new' | null>(null)
const customers = ref<Buyer[]>([])
const catalog = ref<Product[]>([])
const loadingOptions = ref(false)
const saving = ref(false)
const saved = ref('')
const formError = ref('')
const trackerId = ref('')
const refundReference = ref('')
const paymentReference = ref('')
const draft = reactive({ customer_id: '', items: [{ product_id: '', quantity: 1 }] })
const ship = reactive({ carrier: '', tracking_no: '', status: 'pending', last_location: '', last_event_at: '', eta_at: '', delivered_at: '' })
const total = computed(() => draft.items.reduce((sum, line) => sum + (catalog.value.find(row => row.id === line.product_id)?.price_cents ?? 0) * line.quantity, 0))

async function loadOptions<T>(url: string) {
  const results: T[] = []
  let cursor: string | null = null
  do {
    const separator = url.includes('?') ? '&' : '?'
    const page: Page<T> = await api(`${url}${separator}limit=100&cursor=${encodeURIComponent(cursor ?? '')}`)
    results.push(...page.items)
    cursor = page.next_cursor
  } while (cursor)
  return results
}

async function create() {
  selection.value = 'new'
  draft.customer_id = ''
  draft.items = [{ product_id: '', quantity: 1 }]
  saved.value = formError.value = ''
  loadingOptions.value = true
  try {
    const [buyers, products] = await Promise.all([loadOptions<Buyer>('/admin/customers'), loadOptions<Product>('/admin/products?status=active')])
    customers.value = buyers
    catalog.value = products
  } catch (reason) {
    formError.value = messageFor(reason)
  } finally { loadingOptions.value = false }
}

function localTime(value?: string | null) {
  if (!value) return ''
  const time = new Date(value)
  return new Date(time.getTime() - time.getTimezoneOffset() * 60000).toISOString().slice(0, 16)
}
const toISO = (value: string) => value ? new Date(value).toISOString() : null

function open(order: Order, clear = true) {
  if (clear) saved.value = ''
  formError.value = ''
  selection.value = order
  trackerId.value = order.shipment?.tracker_id ?? ''
  refundReference.value = order.cancel_refund_reference ?? ''
  paymentReference.value = order.stripe_payment_id ?? ''
  const data = order.shipment
  const defaultStatus = order.status === 'delivered' ? 'delivered' : order.status === 'shipped' ? 'in_transit' : 'pending'
  Object.assign(ship, {
    carrier: data?.carrier ?? '', tracking_no: data?.tracking_no ?? '', status: data?.status ?? defaultStatus,
    last_location: data?.last_location ?? '', last_event_at: localTime(data?.last_event_at),
    eta_at: localTime(data?.eta_at), delivered_at: localTime(data?.delivered_at),
  })
}

async function saveOrder(action: 'create' | 'shipment' | 'cancel' | 'sync' | 'payment' | 'refund') {
  const current = selection.value
  if (!current || saving.value) return
  if (current !== 'new' && action === 'cancel' && !await askConfirm({
    title:'取消订单？',detail:'订单 ' + current.order_no + ' 将停止发货。已付款订单还需跟进退款。',action:'确认取消订单',cancel:'保留订单',danger:true
  })) return
  saving.value = true
  formError.value = ''
  try {
    let result: Order
    if (action === 'create') {
      result = await write<Order>('/admin/orders', 'POST', draft)
    } else if (current !== 'new' && action === 'shipment') {
      result = await write<Order>(`/admin/orders/${current.id}/shipment`, 'PUT', {
        ...ship, last_location: ship.last_location.trim() || null, last_event_at: toISO(ship.last_event_at),
        eta_at: ship.status === 'delivered' ? null : toISO(ship.eta_at),
        delivered_at: ship.status === 'delivered' ? toISO(ship.delivered_at) : null,
      })
    } else if (current !== 'new' && action === 'cancel') {
      result = await write<Order>(`/admin/orders/${current.id}`, 'PATCH', { status: 'cancelled' })
    } else if (current !== 'new' && action === 'sync') {
      result = await write<Order>(`/admin/orders/${current.id}/shipment/sync`, 'POST', { tracker_id: trackerId.value.trim() || null })
    } else if (current !== 'new' && action === 'refund') {
      result = await write<Order>(`/admin/orders/${current.id}/cancel-refund`, 'POST', { refund_reference: refundReference.value.trim() })
    } else if (current !== 'new' && action === 'payment') {
      result = await write<Order>(`/admin/orders/${current.id}/payment`, 'POST', { payment_reference: paymentReference.value.trim() })
    } else return
    open(result, false)
    saved.value = { create: '订单已创建。', shipment: '物流信息已更新。', cancel: '订单已取消。',
      refund: '已核对退款回执。', sync: '承运商轨迹已同步。', payment: '订单支付凭证已核对。' }[action]
    await listing.load()
  } catch (reason) { formError.value = messageFor(reason) }
  finally { saving.value = false }
}

function validShipStatus(status: Shipment['status'], order: Order) {
  return order.status === 'delivered' ? status === 'delivered' : order.status !== 'shipped' || status !== 'pending'
}
const shipmentStatuses: Shipment['status'][] = ['pending', 'in_transit', 'delivered', 'exception']
</script>

<template>
  <header class="page-heading"><div><h1>订单与物流</h1><p>查看订单明细、更新运单及处理待发货订单。</p></div><button :disabled="saving || loadingOptions" @click="create">＋ 新建订单</button></header>
  <p v-if="saved" class="notice" role="status">{{ saved }}</p>
  <div class="workspace-grid" :class="{ 'has-editor': selection }">
    <section class="panel" aria-label="订单列表">
      <form class="table-tools" @submit.prevent="listing.search">
        <label class="search"><span class="sr-only">搜索订单</span><input v-model="filters.q" placeholder="搜索订单号或顾客" /></label>
        <label><span class="sr-only">订单状态</span><select v-model="filters.status" @change="listing.search"><option value="">全部状态</option><option v-for="status in ['processing', 'shipped', 'delivered', 'cancelled']" :key="status" :value="status">{{ labels[status] }}</option></select></label>
        <button class="button-secondary">搜索</button>
      </form>
      <p v-if="error" class="error panel-body" role="alert">{{ error }} <button class="button-secondary" :disabled="busy" @click="listing.load()">重试</button></p>
      <LoadingShape v-else-if="busy" kind="rows" label="正在加载订单…" />
      <EmptyResult v-else-if="!items.length" text="暂无匹配订单。" :reset="Object.values(filters).some(Boolean)" @reset="listing.reset" />
      <div v-else class="table-scroll"><table class="responsive-records"><thead><tr><th>订单</th><th>顾客</th><th class="numeric">金额</th><th>状态</th><th><span class="sr-only">操作</span></th></tr></thead><tbody>
        <tr v-for="order in items" :key="order.id"><td data-label="订单"><strong class="mono">{{ order.order_no }}</strong><small v-if="order.order_no.startsWith('ORDZM')">模拟订单</small><small>{{ dateTime(order.placed_at) }}</small></td><td data-label="顾客">{{ order.customer_name }}</td><td data-label="金额" class="numeric">{{ money(order.total_cents) }}</td><td data-label="状态"><span class="status" :data-state="order.status">{{ labels[order.status] }}</span><small v-if="order.cancel_refund_status">{{ refundLabels[order.cancel_refund_status] }}</small></td><td data-label="操作"><button class="button-text" :disabled="saving" :aria-label="`查看 ${order.order_no}`" @click="open(order)">查看</button></td></tr>
      </tbody></table></div>
      <div class="table-footer"><span>本页 {{ items.length }} 条</span><div v-if="trail.length > 1 || nextCursor"><button class="button-secondary" :disabled="trail.length < 2 || busy" @click="listing.previous">上一页</button> <button class="button-secondary" :disabled="!nextCursor || busy" @click="listing.next">下一页</button></div></div>
    </section>
    <section v-if="selection" class="panel editor" aria-label="订单详情">
      <div class="panel-heading"><h2>{{ selection === 'new' ? '新建订单' : selection.order_no }}</h2><button class="button-text" :disabled="saving" @click="selection = null">关闭</button></div>
      <p v-if="formError" class="error panel-body" role="alert">{{ formError }}</p>
      <template v-if="selection === 'new'">
        <LoadingShape v-if="loadingOptions" kind="rows" label="正在加载顾客与商品…" />
        <form v-else class="panel-body editor-form" @submit.prevent="saveOrder('create')">
          <label>顾客<select v-model="draft.customer_id" required><option value="" disabled>选择顾客</option><option v-for="buyer in customers" :key="buyer.id" :value="buyer.id">{{ buyer.display_name }}（{{ buyer.login_name }}）</option></select></label>
          <fieldset v-for="(line, index) in draft.items" :key="index" class="line-item"><legend>商品明细 {{ index + 1 }}</legend>
            <label>商品<select v-model="line.product_id" required><option value="" disabled>选择商品</option><option v-for="product in catalog" :key="product.id" :value="product.id" :disabled="draft.items.some((other, pos) => pos !== index && other.product_id === product.id)">{{ product.name }} · {{ money(product.price_cents) }}</option></select></label>
            <label>数量<input v-model.number="line.quantity" type="number" min="1" max="99" required /></label>
            <button v-if="draft.items.length > 1" type="button" class="button-text" @click="draft.items.splice(index, 1)">移除</button>
          </fieldset>
          <button type="button" class="button-secondary" :disabled="draft.items.length >= 20" @click="draft.items.push({product_id: '', quantity: 1})">＋ 添加商品</button>
          <p class="numeric">订单小计 <strong>{{ money(total) }}</strong></p>
          <button :disabled="saving || !customers.length || !catalog.length">保存订单</button>
        </form>
      </template>
      <template v-else>
        <div class="panel-body order-details">
          <div class="split-line"><span>{{ selection.customer_name }}</span><span class="status" :data-state="selection.status">{{ labels[selection.status] }}</span></div>
          <p class="muted">下单时间 {{ dateTime(selection.placed_at) }}</p>
          <ul><li v-for="item in selection.items" :key="item.sku"><span>{{ item.name }} ×{{ item.quantity }}</span><strong>{{ money(item.unit_price_cents * item.quantity) }}</strong></li></ul>
          <p class="split-line"><span>合计</span><strong>{{ money(selection.total_cents) }}</strong></p>
          <button v-if="selection.status === 'processing'" class="button-text danger" :disabled="saving" @click="saveOrder('cancel')">取消订单</button>
        </div>
        <form v-if="selection.status !== 'cancelled'" class="panel-body editor-form logistics-form" @submit.prevent="saveOrder('shipment')">
          <h3>物流信息</h3>
          <div class="fields-row"><label>承运商<input v-model="ship.carrier" maxlength="100" required /></label><label>运单号<input v-model="ship.tracking_no" maxlength="60" required /></label></div>
          <label>物流状态<select v-model="ship.status"><option v-for="status in shipmentStatuses.filter(value => validShipStatus(value, selection as Order))" :key="status" :value="status">{{ labels[status] }}</option></select></label>
          <label>最新节点<input v-model="ship.last_location" maxlength="150" /></label>
          <label>轨迹时间<input v-model="ship.last_event_at" type="datetime-local" /></label>
          <label v-if="ship.status === 'delivered'">签收时间<input v-model="ship.delivered_at" type="datetime-local" required /></label>
          <label v-else>预计送达<input v-model="ship.eta_at" type="datetime-local" /></label>
          <button :disabled="saving">保存物流</button>
        </form>
        <form v-if="selection.shipment && selection.status !== 'cancelled'" class="panel-body editor-form logistics-form" @submit.prevent="saveOrder('sync')">
          <h3>承运商轨迹</h3>
          <label>EasyPost Tracker ID<input v-model="trackerId" maxlength="100" pattern="trk_[A-Za-z0-9]+" :readonly="Boolean(selection.shipment.tracker_id)" required /></label>
          <p v-if="selection.shipment.tracker_id" class="muted">最近核对 {{ dateTime(selection.shipment.synced_at) }}</p>
          <button class="button-secondary" :disabled="saving || !trackerId.trim()">同步承运商轨迹</button>
        </form>
        <form v-if="selection.cancel_refund_status" class="panel-body editor-form logistics-form" @submit.prevent="saveOrder('refund')">
          <h3>取消退款 · {{ refundLabels[selection.cancel_refund_status] }}</h3>
          <p>原支付渠道全额退回 {{ money(selection.paid_cents ?? 0) }}。请在支付平台处理后核对回执。</p>
          <label>Stripe Refund ID<input v-model="refundReference" maxlength="100" pattern="re_[A-Za-z0-9]+" :readonly="selection.cancel_refund_status === 'refunded'" required /></label>
          <button class="button-secondary" :disabled="saving || !refundReference.trim()">核对退款回执</button>
        </form>
        <form class="panel-body editor-form logistics-form" @submit.prevent="saveOrder('payment')">
          <h3>订单支付凭证</h3>
          <label>Stripe PaymentIntent ID<input v-model="paymentReference" maxlength="100" pattern="pi_[A-Za-z0-9]+" :readonly="Boolean(selection.stripe_payment_id)" required /></label>
          <p v-if="selection.paid_cents !== null" class="muted">实付 {{ money(selection.paid_cents) }} · 实际优惠 {{ money(selection.discount_cents ?? 0) }}</p>
          <button class="button-secondary" :disabled="saving || !paymentReference.trim()">核对订单支付</button>
        </form>
      </template>
    </section>
  </div>
</template>
