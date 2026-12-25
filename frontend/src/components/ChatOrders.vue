<script setup lang="ts">
import { ref, onMounted } from 'vue'
import { useListing, labels, dateTime, refundLabels, type Order } from '../workspace'
import type { Ticket } from '../tickets'
import { api } from '../api'
const props = defineProps<{ initial: string }>()
const emit = defineEmits<{ choose: [text: string]; close: []; ticket: [number: string] }>()
const mode = ref(props.initial)
const listing = useListing<Order>('/customer/orders')
const { items, busy, error, filters, trail, nextCursor } = listing
const caseLoading = ref(true)
const cases = ref<Ticket[]>([])
onMounted(async () => {
  try {
    const page = await api<{items: Ticket[]}>('/tickets')
    cases.value = page.items.filter(t => t.return_case?.service_kind === 'return' && t.status !== 'resolved')
  } catch { caseError.value = true } finally { caseLoading.value = false }
})
const caseError = ref(false)
</script>
<template>
  <section class="picker" aria-label="选择订单">
    <div class="split-line">
      <div class="actions">
        <button v-for="(label, key) in {tracking:'查物流', return:'退货资格', refund:'退款进度'}" :key="key" type="button" :aria-pressed="mode === key" class="button-text" @click="mode = key">{{ label }}</button>
      </div>
      <button type="button" class="button-text" @click="emit('close')">关闭</button>
    </div>
    <template v-if="mode === 'refund'">
      <small>近期进行中的退货与退款工单</small>
      <p v-if="caseError" role="alert">暂时无法获取售后工单</p>
      <button v-for="t in cases" :key="t.ticket_no" class="button-secondary" type="button" @click="emit('ticket', t.ticket_no)">{{ t.order_no }} · {{ t.return_case?.label }} · 查看工单</button>
      <small v-if="!cases.length && !caseError && !caseLoading">暂无进行中的退货工单</small>
      <small>取消订单退款</small>
    </template>
    <form class="actions" @submit.prevent="listing.search"><input v-model="filters.q" aria-label="按订单号查找" placeholder="输入订单号" /><button class="button-secondary">查找</button></form>
    <p v-if="error" role="alert">{{ error }}</p>
    <small v-else-if="busy">正在查询订单…</small>
    <template v-else>
      <article v-for="o in items.filter(row => mode !== 'refund' || row.cancel_refund_status)" :key="o.order_no">
        <small>{{ o.order_no }} · {{ dateTime(o.placed_at) }} · {{ labels[o.status] }}</small>
        <template v-if="mode === 'return'">
          <button v-for="item in o.items" :key="item.sku" type="button" class="button-secondary" @click="emit('choose', o.order_no + ' 的 ' + item.sku + ' 能退货吗？')">{{ item.name }} ×{{ item.quantity }}</button>
        </template>
        <RouterLink v-else-if="mode === 'refund' && o.cancel_refund_status" :to="{ path: '/customer', query: { order: o.order_no } }">{{ refundLabels[o.cancel_refund_status] }} · 查看订单</RouterLink>
        <button v-else type="button" class="button-secondary" @click="emit('choose', '帮我查一下 ' + o.order_no + ' 的物流')">{{ o.items.map(i => i.name).join('、') }} ›</button>
      </article>
      <small v-if="!items.length || (mode === 'refund' && !items.some(o => o.cancel_refund_status))">本页没有匹配的订单</small>
    </template>
    <div v-if="trail.length > 1 || nextCursor" class="actions">
      <button type="button" class="button-text" :disabled="busy || trail.length === 1" @click="listing.previous">上一页</button>
      <button type="button" class="button-text" :disabled="busy || !nextCursor" @click="listing.next">下一页</button>
    </div>
  </section>
</template>
<style scoped>
.picker,article { display:grid; gap:.5rem; min-width:0 }
.picker { padding:1rem; max-height: min(44dvh,23rem); overflow:auto; background:var(--surface-panel); border-top:1px solid var(--line) }
article { border-top:1px solid var(--line); padding-top:.5rem }
.picker button { white-space:normal; height:auto }
.picker [aria-pressed=true] { color:var(--brand-deep); background:var(--tint) }
input { flex:1; min-width:6rem }
</style>
