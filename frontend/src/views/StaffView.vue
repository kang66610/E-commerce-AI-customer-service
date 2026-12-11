<script setup lang="ts">
import { computed, onMounted, ref, shallowRef } from 'vue'
import { api, ApiError } from '../api'
import { user, write } from '../session'
import { ticketKinds, ticketStatuses, type Ticket, type TicketKind } from '../tickets'
import { dateTime, messageFor, useListing, type Page } from '../workspace'

type Assignee = { id: string; name: string }
const listing = useListing<Ticket>('/staff/tickets', { q: '', status: '', kind: '' })
const { items, filters, error, busy, nextCursor, trail } = listing
const selected = shallowRef<Ticket | null>(null)
const detailLoading = ref(false)
const writing = ref(false)
const feedback = ref('')
const detailError = ref('')
const replyText = ref('')
const resolution = ref('')
const assignee = ref('')
const roster = shallowRef<Assignee[]>([])
let detailGeneration = 0
let lastReply: { ticket: string; id: string; text: string } | null = null
const suggestions: Record<TicketKind, string> = {
  general: '您好，我是人工客服，已看到您的诉求。请补充订单号或具体情况，我会继续跟进。',
  logistics: '您好，已收到物流咨询。请提供订单号，我会核对最新节点并同步预计送达时间。',
  after_sale: '您好，已收到退货申请。我正在核对订单状态、购买时政策与退货窗口，稍后同步处理结果。',
}
const suggestedReply = computed(() => selected.value ? suggestions[selected.value.kind] : '')

async function open(number: string, reset = true) {
  const generation = ++detailGeneration
  detailLoading.value = true
  if (reset) {
    selected.value = null
    replyText.value = resolution.value = feedback.value = detailError.value = ''
    lastReply = null
  }
  try {
    const ticket = await api<Ticket>(`/staff/tickets/${number}`)
    if (generation !== detailGeneration) return
    selected.value = ticket
    assignee.value = ticket.assignee_id ?? ''
  } catch (reason) {
    if (generation !== detailGeneration) return
    selected.value = null
    if (reset) detailError.value = messageFor(reason)
  } finally {
    if (generation === detailGeneration) detailLoading.value = false
  }
}

function close() {
  detailGeneration++
  detailLoading.value = false
  selected.value = null
  detailError.value = ''
}

async function refreshQueue() {
  const number = selected.value?.ticket_no
  await Promise.all([listing.load(), number ? open(number, false) : Promise.resolve()])
}

async function action(action: 'claim' | 'assign' | 'resolve') {
  const ticket = selected.value
  if (!ticket || writing.value) return
  writing.value = true
  detailError.value = feedback.value = ''
  try {
    await write(`/staff/tickets/${ticket.ticket_no}/actions`, 'POST', {
      action, expected_version: ticket.version,
      ...(action === 'assign' ? { assignee_id: assignee.value } : {}),
      ...(action === 'resolve' ? { resolution: resolution.value } : {}),
    })
    feedback.value = { claim: '工单已认领。', assign: '工单已指派。', resolve: '工单已结案，处理结果已同步到顾客对话。' }[action]
    if (action === 'resolve') resolution.value = ''
    await Promise.all([open(ticket.ticket_no, false), listing.load()])
  } catch (reason) {
    detailError.value = messageFor(reason)
    if (reason instanceof ApiError && reason.status === 409) await Promise.all([open(ticket.ticket_no, false), listing.load()])
  } finally { writing.value = false }
}

async function reply() {
  const ticket = selected.value
  const text = replyText.value.trim()
  if (!ticket || !text || writing.value) return
  if (lastReply?.ticket !== ticket.ticket_no || lastReply.text !== text) {
    lastReply = { ticket: ticket.ticket_no, text, id: crypto.randomUUID() }
  }
  writing.value = true
  detailError.value = feedback.value = ''
  try {
    await write(`/staff/tickets/${ticket.ticket_no}/replies`, 'POST', { request_id: lastReply.id, text })
    replyText.value = ''
    lastReply = null
    feedback.value = '回复已同步到顾客对话。'
    await Promise.all([open(ticket.ticket_no, false), listing.load()])
  } catch (reason) {
    detailError.value = messageFor(reason)
    if (reason instanceof ApiError && reason.status === 409) await open(ticket.ticket_no, false)
  } finally { writing.value = false }
}

onMounted(async () => {
  if (user.value?.role === 'admin') {
    try { roster.value = (await api<Page<Assignee>>('/staff/ticket-assignees?limit=100')).items }
    catch (reason) { detailError.value = messageFor(reason) }
  }
})
</script>

<template>
  <header class="page-heading"><div><h1>客服工作台</h1><p>查看待受理工单，跟进人工咨询与售后申请。</p></div><button class="button-secondary" :disabled="busy || writing" @click="refreshQueue">刷新队列</button></header>
  <p v-if="feedback" class="notice" role="status">{{ feedback }}</p>
  <p v-if="detailError" class="error" role="alert">{{ detailError }}</p>
  <div class="workspace-grid" :class="{ 'has-editor': selected || detailLoading }">
    <section class="panel" aria-label="工单队列">
      <form class="table-tools" @submit.prevent="listing.search">
        <label class="search"><span class="sr-only">搜索工单</span><input v-model="filters.q" placeholder="输入工单编号" /></label>
        <label><span class="sr-only">工单状态</span><select v-model="filters.status" @change="listing.search"><option value="">全部状态</option><option v-for="(label, key) in ticketStatuses" :key="key" :value="key">{{ label }}</option></select></label>
        <label><span class="sr-only">工单类别</span><select v-model="filters.kind" @change="listing.search"><option value="">全部类别</option><option v-for="(label, key) in ticketKinds" :key="key" :value="key">{{ label }}</option></select></label>
        <button class="button-secondary">搜索</button>
      </form>
      <p v-if="error" class="error panel-body" role="alert">{{ error }}</p>
      <p v-else-if="busy" class="panel-body muted" role="status">正在加载队列…</p>
      <p v-else-if="!items.length" class="panel-body muted">暂无匹配工单。</p>
      <div v-else class="table-scroll"><table><thead><tr><th>工单</th><th>类别</th><th>状态</th><th><span class="sr-only">操作</span></th></tr></thead><tbody>
        <tr v-for="ticket in items" :key="ticket.ticket_no"><td><strong class="mono">{{ ticket.ticket_no }}</strong><small>{{ dateTime(ticket.updated_at) }}</small></td><td>{{ ticketKinds[ticket.kind] }}</td><td><span class="status" :data-state="ticket.status">{{ ticketStatuses[ticket.status] }}</span></td><td><button :disabled="writing" class="button-text" :aria-label="`查看 ${ticket.ticket_no}`" @click="open(ticket.ticket_no)">查看</button></td></tr>
      </tbody></table></div>
      <div class="table-footer"><span>本页 {{ items.length }} 条</span><div v-if="trail.length > 1 || nextCursor"><button class="button-secondary" :disabled="trail.length < 2 || busy" @click="listing.previous">上一页</button> <button class="button-secondary" :disabled="!nextCursor || busy" @click="listing.next">下一页</button></div></div>
    </section>
    <section v-if="detailLoading || selected" class="panel editor" aria-label="工单详情">
      <header class="panel-heading"><h2 class="mono">{{ selected?.ticket_no ?? '工单详情' }}</h2><button :disabled="writing" class="button-text" @click="close">关闭</button></header>
      <p v-if="detailLoading" class="panel-body muted" role="status">正在加载工单详情…</p>
      <template v-else-if="selected">
        <div class="panel-body detail-sheet">
          <div class="split-line"><strong>{{ ticketKinds[selected.kind] }}</strong><span class="status" :data-state="selected.status">{{ ticketStatuses[selected.status] }}</span></div>
          <p class="document-text">{{ selected.summary }}</p>
          <dl><dt v-if="selected.order_no">关联订单</dt><dd v-if="selected.order_no" class="mono">{{ selected.order_no }}</dd><dt v-if="selected.assignee_name">受理人</dt><dd v-if="selected.assignee_name">{{ selected.assignee_name }}</dd></dl>
          <ul v-if="selected.evidence?.length" class="chat-citations" aria-label="政策依据"><li v-for="evidence in selected.evidence" :key="evidence.article_key">{{ evidence.title }} · v{{ evidence.version_no }}</li></ul>
          <button v-if="selected.status === 'pending' && user?.role === 'staff'" :disabled="writing" @click="action('claim')">认领工单</button>
          <form v-if="selected.status !== 'resolved' && user?.role === 'admin'" class="editor-form" @submit.prevent="action('assign')"><label>指派客服<select v-model="assignee" required><option value="" disabled>选择客服</option><option v-for="entry in roster" :key="entry.id" :value="entry.id">{{ entry.name }}</option></select></label><button class="button-secondary" :disabled="writing || !assignee">保存指派</button></form>
        </div>
        <section v-if="selected.messages?.length" class="ticket-log panel-body" aria-label="沟通记录">
          <h3>沟通记录</h3><article v-for="message in selected.messages" :key="message.id"><small>{{ { customer: '顾客', staff: '人工客服', assistant: '系统' }[message.role] }} · {{ dateTime(message.created_at) }}</small><p class="document-text">{{ message.text }}</p></article>
        </section>
        <template v-if="selected.status === 'in_progress'">
          <section class="panel-body staff-assist" aria-label="Agent 辅助">
            <div class="split-line"><h3>Agent 辅助</h3><small>模板草稿 · 发送前请核对</small></div>
            <p class="document-text">{{ suggestedReply }}</p>
            <div class="actions"><button type="button" class="button-text" :disabled="writing" @click="replyText = suggestedReply">填入回复框</button></div>
          </section>
          <form class="panel-body editor-form logistics-form" @submit.prevent="reply"><label>回复顾客<textarea v-model="replyText" required maxlength="2000" rows="3" /></label><button :disabled="writing || !replyText.trim()">发送回复</button></form>
          <form class="panel-body editor-form logistics-form" @submit.prevent="action('resolve')"><label>处理结果<textarea v-model="resolution" required maxlength="2000" rows="3" /></label><button class="button-secondary" :disabled="writing || !resolution.trim()">确认结案</button></form>
        </template>
        <div v-else-if="selected.status === 'resolved' && selected.resolution" class="panel-body detail-sheet logistics-form"><h3>处理结果</h3><p class="document-text">{{ selected.resolution }}</p><small>结案于 {{ dateTime(selected.resolved_at ?? null) }}</small></div>
      </template>
    </section>
  </div>
</template>
