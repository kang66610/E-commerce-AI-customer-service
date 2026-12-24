<script setup lang="ts">
import { askConfirm } from '../experience'
import ProgressRail from './ProgressRail.vue'
import { computed, ref, watch } from 'vue'
import { ApiError } from '../api'
import { user, write } from '../session'
import type { ReturnCase } from '../tickets'
import { dateTime, messageFor, money } from '../workspace'

const props = defineProps<{ record: ReturnCase; ticketNo: string; customer?: boolean }>()
const emit = defineEmits<{ changed: [] }>()
const record = computed(() => props.record)
const status = computed(() => record.value.status)
const exchange = computed(() => record.value.service_kind === 'exchange')
const admin = computed(() => user.value?.role === 'admin')
const tracking = ref('')
const replacement = ref('')
const note = ref('')
const refund = ref('')
const amountYuan = ref<number | ''>('')
const busy = ref(false)
const error = ref('')
let lastAttempt: { key: string; requestId: string } | undefined

watch(() => props.record.id, () => {
  refund.value = record.value.refund_reference ?? ''
  tracking.value = replacement.value = note.value = error.value = ''
  amountYuan.value = ''
  lastAttempt = undefined
}, { immediate: true })

const customerCanShip = computed(() => props.customer && status.value === 'approved')
const review = computed(() => !props.customer && ['requested', 'return_shipped'].includes(status.value))
const canSync = computed(() => !props.customer && admin.value
  && ['refund_approved', 'refund_pending', 'refund_failed'].includes(status.value))
const amountCents = computed(() => typeof amountYuan.value === 'number' ? Math.round(amountYuan.value * 100) : 0)

async function act(action: string, fields: Record<string, string | number | null> = {}) {
  if (busy.value) return
  if (action.startsWith('reject_') && !await askConfirm({title:'拒绝本次售后？',detail:'请核对工单 ' + props.ticketNo + ' 的审核说明，顾客将看到处理结果。',action:'确认拒绝',danger:true})) return
  if (action === 'approve_refund' && !await askConfirm({title:'审批退款金额？', detail:props.ticketNo + ' · ' + money(amountCents.value) + '，请核对订单及实际支付金额。',action:'确认审批'})) return
  const path = props.customer ? `/tickets/${props.ticketNo}/return-shipment` : `/staff/tickets/${props.ticketNo}/return-actions`
  const data = { expected_version: record.value.version, ...(props.customer ? {} : { action }), ...fields }
  const key = JSON.stringify([path, data])
  if (lastAttempt?.key !== key) lastAttempt = { key, requestId: crypto.randomUUID() }
  busy.value = true
  error.value = ''
  try {
    await write<ReturnCase>(path, 'POST', { ...data, request_id: lastAttempt.requestId })
    lastAttempt = undefined
    note.value = ''
    emit('changed')
  } catch (reason) {
    error.value = messageFor(reason)
    if (reason instanceof ApiError && reason.status === 409) emit('changed')
  } finally { busy.value = false }
}
</script>

<template>
  <section class="detail-sheet editor-form" aria-label="商品售后进度">
    <ProgressRail :status="status" :kind="record.service_kind" />
    <div class="split-line"><h3>{{ exchange ? '商品换货' : '商品售后' }}</h3><span class="status" :data-state="status === 'refunded' || status === 'exchanged' ? 'resolved' : status === 'rejected' || status === 'refund_failed' ? 'exception' : 'in_progress'">{{ record.label }}</span></div>
    <dl>
      <dt>更新时间</dt><dd>{{ dateTime(record.updated_at) }}</dd>
      <template v-if="record.tracking_no"><dt>寄回运单</dt><dd class="mono">{{ record.tracking_no }}</dd></template>
      <template v-if="record.replacement_tracking_no"><dt>换出商品运单</dt><dd class="mono">{{ record.replacement_tracking_no }}</dd></template>
      <template v-if="record.amount_cents"><dt>{{ status === 'refunded' ? '已退款' : '审批金额' }}</dt><dd>{{ money(record.amount_cents) }}</dd></template>
      <template v-if="admin && !customer"><dt>售后单 ID</dt><dd class="mono">{{ record.id }}</dd></template>
    </dl>
    <p v-if="error" class="error" role="alert">{{ error }}</p>
    <form v-if="customerCanShip" class="editor-form" @submit.prevent="act('ship_return', { tracking_no: tracking.trim() })">
      <label>寄回运单号<input v-model="tracking" maxlength="60" minlength="4" required /></label>
      <button class="button-secondary" :disabled="busy || !tracking.trim()">提交寄回运单</button>
    </form>
    <div v-if="review" class="editor-form">
      <label>审核说明<textarea v-model="note" rows="2" maxlength="500" /></label>
      <div class="actions">
        <button class="button-secondary" :disabled="busy" @click="act(status === 'requested' ? 'approve_return' : 'accept_inspection', { note: note.trim() || null })">{{ status === 'requested' ? (exchange ? '批准换货' : '批准退货') : '通过验收' }}</button>
        <button class="button-text" :disabled="busy" @click="act(status === 'requested' ? 'reject_return' : 'reject_inspection', { note: note.trim() || null })">{{ status === 'requested' ? '拒绝申请' : '验收不通过' }}</button>
      </div>
    </div>
    <form v-if="!customer && exchange && status === 'inspected'" class="editor-form" @submit.prevent="act('ship_replacement', { tracking_no: replacement.trim() })">
      <label>换出商品运单号<input v-model="replacement" maxlength="60" minlength="4" pattern="[A-Za-z0-9\-]+" required /></label>
      <button class="button-secondary" :disabled="busy || !replacement.trim()">登记换出商品</button>
    </form>
    <button v-if="!customer && exchange && status === 'replacement_shipped'" class="button-secondary" :disabled="busy" @click="act('complete_exchange')">确认换货完成</button>
    <form v-if="!customer && !exchange && admin && status === 'inspected'" class="editor-form" @submit.prevent="act('approve_refund', { amount_cents: amountCents })">
      <label>退款金额（元）<input v-model.number="amountYuan" type="number" min="0.01" step="0.01" required /></label>
      <button class="button-secondary" :disabled="busy || !amountCents">审批退款金额</button>
    </form>
    <form v-if="canSync" class="editor-form" @submit.prevent="act('sync_refund', { refund_reference: refund.trim() })">
      <label>Stripe 退款回执编号<input v-model="refund" maxlength="100" pattern="re_[A-Za-z0-9]+" required /></label>
      <button class="button-secondary" :disabled="busy || !refund.trim()">核对退款回执</button>
    </form>
  </section>
</template>
