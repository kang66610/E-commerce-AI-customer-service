<script setup lang="ts">
import { computed, nextTick, ref } from 'vue'
import { api } from '../api'
import { dateTime, labels, messageFor, money, useListing, type Order, type Shipment } from '../workspace'

type Tracking = { shipment: Shipment | null }
type Eligibility = { message: string; policy: { title: string; version_no: number } | null }
const listing = useListing<Order>('/customer/orders')
const { items, filters, error, busy, nextCursor, trail } = listing
const selected = ref('')
const mode = ref<'tracking' | 'return-eligibility'>('tracking')
const result = ref<Tracking | Eligibility | null>(null)
const detailError = ref('')
const eligibilitySku = ref('')
const selectedOrder = computed(() => items.value.find(order => order.order_no === selected.value))
const editor = ref<HTMLElement | null>(null)
let request = 0

async function detail(order: string, kind: typeof mode.value, sku = '') {
  const generation = ++request
  const wasOpen = Boolean(selected.value)
  selected.value = order
  mode.value = kind
  eligibilitySku.value = sku
  result.value = null
  detailError.value = ''
  if (!wasOpen && window.matchMedia('(max-width: 72rem)').matches) {
    await nextTick()
    editor.value?.scrollIntoView({ behavior: 'smooth', block: 'start' })
  }
  try {
    const response = await api<Tracking | Eligibility>(`/customer/orders/${encodeURIComponent(order)}/${kind}${sku ? '?sku=' + encodeURIComponent(sku) : ''}`)
    if (generation === request) result.value = response
  } catch (reason) { if (generation === request) detailError.value = messageFor(reason) }
}

function close() { request++; selected.value = '' }
</script>

<template>
  <header class="page-heading"><div><h1>我的订单</h1><p>查询购买记录、包裹进度与退货资格。</p></div><RouterLink class="button-secondary link-button" to="/customer/help">查看帮助中心</RouterLink></header>
  <div class="workspace-grid" :class="{ 'has-editor': selected }">
    <section class="panel" aria-label="我的订单列表" :aria-busy="busy">
      <form class="table-tools" @submit.prevent="listing.search"><label class="search"><span class="sr-only">搜索订单</span><input v-model="filters.q" placeholder="输入订单号" /></label><button class="button-secondary">搜索</button></form>
      <p v-if="error" class="error panel-body" role="alert">{{ error }}</p>
      <p v-else-if="busy" class="panel-body muted" role="status">正在加载订单…</p>
      <p v-else-if="!items.length" class="panel-body muted">暂无匹配订单。</p>
      <div v-else class="customer-orders"><article v-for="order in items" :key="order.order_no">
        <header class="split-line"><div><strong class="mono">{{ order.order_no }}</strong><small>{{ dateTime(order.placed_at) }}</small></div><span class="status" :data-state="order.status">{{ labels[order.status] }}</span></header>
        <ul><li v-for="item in order.items" :key="item.sku">{{ item.name }} ×{{ item.quantity }}</li></ul>
        <small v-if="order.paid_cents !== null">实付 {{ money(order.paid_cents) }} · 实际优惠 {{ money(order.discount_cents ?? 0) }}</small>
        <footer class="split-line"><strong class="numeric">{{ money(order.total_cents) }}</strong><div class="actions"><button class="button-text" :aria-label="`查询 ${order.order_no} 退货资格`" @click="detail(order.order_no, 'return-eligibility')">退货资格</button><button class="button-secondary" :aria-label="`查询 ${order.order_no} 物流`" @click="detail(order.order_no, 'tracking')">查看物流</button></div></footer>
      </article></div>
      <div v-if="trail.length > 1 || nextCursor" class="table-footer"><button class="button-secondary" :disabled="trail.length < 2 || busy" @click="listing.previous">上一页</button><button class="button-secondary" :disabled="!nextCursor || busy" @click="listing.next">下一页</button></div>
    </section>
    <section v-if="selected" ref="editor" class="panel editor" aria-live="polite">
      <div class="panel-heading"><h2>{{ mode === 'tracking' ? '物流详情' : '退货资格' }}</h2><button class="button-text" @click="close">关闭</button></div>
      <div class="panel-body detail-sheet">
        <p class="mono muted">{{ selected }}</p>
        <label v-if="mode === 'return-eligibility' && (selectedOrder?.items.length ?? 0) > 1">查询商品
          <select v-model="eligibilitySku" @change="detail(selected, 'return-eligibility', eligibilitySku)">
            <option value="">整单</option><option v-for="item in selectedOrder?.items" :key="item.sku" :value="item.sku">{{ item.name }}</option>
          </select>
        </label>
        <p v-if="detailError" class="error" role="alert">{{ detailError }}</p>
        <p v-else-if="!result" class="muted" role="status">正在查询…</p>
        <template v-else-if="'shipment' in result">
          <template v-if="result.shipment"><span class="status" :data-state="result.shipment.status">{{ labels[result.shipment.status] }}</span>
            <dl><dt>承运商</dt><dd>{{ result.shipment.carrier }}</dd><dt>运单号</dt><dd class="mono">{{ result.shipment.tracking_no }}</dd><dt>最新节点</dt><dd>{{ result.shipment.last_location || '—' }}</dd><dt>更新于</dt><dd>{{ dateTime(result.shipment.synced_at) }}</dd><dt v-if="result.shipment.eta_at">预计送达</dt><dd v-if="result.shipment.eta_at">{{ dateTime(result.shipment.eta_at) }}</dd></dl>
            <p v-if="result.shipment.stale" class="notice">轨迹超过 24 小时未同步，以下为最近一次核对结果。</p>
            <p v-if="result.shipment.source === 'easypost'" class="muted">轨迹来源 EasyPost<template v-if="result.shipment.provider_mode === 'test'"> · 物流信息待核实</template></p>
            <ol v-if="result.shipment.timeline?.length" class="ticket-log">
              <li v-for="(event, index) in result.shipment.timeline" :key="`${event.at}:${index}`">{{ dateTime(event.at) }} · {{ event.status ? labels[event.status] : '承运商更新' }}<template v-if="event.location"> · {{ event.location }}</template></li>
            </ol>
          </template><p v-else>暂无物流轨迹。</p>
        </template>
        <template v-else><p>{{ result.message }}</p><p v-if="result.policy" class="muted">{{ result.policy.title }} · v{{ result.policy.version_no }}</p></template>
      </div>
    </section>
  </div>
</template>
