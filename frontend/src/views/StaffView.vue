<script setup lang="ts">
import EmptyResult from '../components/EmptyResult.vue'
import LoadingShape from '../components/LoadingShape.vue'
import { computed, onMounted, onUnmounted, ref, shallowRef } from 'vue'
import { api, ApiError } from '../api'
import ChatPhoto from '../components/ChatPhoto.vue'
import ReturnPanel from '../components/ReturnPanel.vue'
import { user, write } from '../session'
import { ticketKinds, ticketPriorities, ticketStatuses, type Ticket, type TicketKind, type TicketPriority } from '../tickets'
import { dateTime, money, labels, messageFor, useListing, type Page } from '../workspace'

type Assignee = { id: string; name: string }
type TicketAction = 'claim' | 'assign' | 'resolve' | 'wait_customer' | 'reopen' | 'set_priority'
const listing = useListing<Ticket>('/staff/tickets', { q: '', status: '', kind: '', priority: '', sla: '' })
const { items, filters, error, busy, nextCursor, trail } = listing
const selected = shallowRef<Ticket | null>(null)
const detailLoading = ref(false)
const writing = ref(false)
const feedback = ref('')
const detailError = ref('')
const replyText = ref('')
const resolution = ref('')
const waitingReason = ref('')
const priority = ref<TicketPriority>('normal')
const queueClock = ref(Date.now())
let queueTimer: ReturnType<typeof setInterval> | undefined
const assignee = ref('')
const roster = shallowRef<Assignee[]>([])
let detailGeneration = 0
let lastReply: { ticket: string; id: string; text: string } | null = null
const suggestions: Record<TicketKind, string> = {
  general: '您好，我是人工客服，已看到您的诉求。请补充订单号或具体情况，我会继续跟进。',
  logistics: '您好，已收到物流咨询。请提供订单号，我会核对最新节点并同步预计送达时间。',
  after_sale: '您好，已收到退货申请。我正在核对订单状态、购买时政策与退货窗口，稍后同步处理结果。',
}
type Assistance = { summary:string; draft:string; source:'model'|'local'; version:number }
const assistant = ref<Assistance>()
const drafting = ref(false)
const snippets = ['您好，感谢您的耐心等待。','方便补充一下遇到问题的时间和具体情况吗？','我们会在此工单同步进展。']
const overview = computed(() => {
  const t = selected.value
  if (!t?.handoff) return ''
  const messages = t.messages ?? []
  const count = messages.filter(m => m.role === 'customer').length
  const last = messages.at(-1)
  return [t.summary, '顾客发言 ' + count + ' 次', last?.role === 'customer' ? '最近一条来自顾客' : '', t.handoff.next_step].filter(Boolean).join(' · ')
})
const prefLabels:Record<string,string> = { budget_cents:'预算', usage:'用途', fit:'偏好', size:'尺寸' }
const suggestedReply = computed(() => assistant.value?.draft || (selected.value ? suggestions[selected.value.kind] : ''))
const drafts = new Map<string,string>()
const seen = ref<Record<string,string>>({})
function unread(ticket:Ticket) {
  return !!ticket.last_customer_at && seen.value[ticket.ticket_no] !== ticket.last_customer_at
}
function waitLabel(ticket: Ticket) {
  if (ticket.first_response_at) return '已首响 · ' + dateTime(ticket.first_response_at)
  if (ticket.status === 'resolved') return '已结案'
  const minutes = Math.max(0, Math.floor((queueClock.value - Date.parse(ticket.created_at)) / 60000))
  return (isOverdue(ticket) ? '首响已超时 · ' : '已等待 ') + (minutes >= 1440 ? Math.floor(minutes / 1440) + ' 天' : minutes >= 60 ? Math.floor(minutes / 60) + ' 小时' : minutes + ' 分钟')
}
function appendReply(text:string) {
  const next = [replyText.value, text].filter(Boolean).join('\n')
  if (next.length <= 2000) replyText.value = next
  else detailError.value = '草稿超过 2000 字，请精简后再插入。'
}
async function generate() {
  const ticket = selected.value
  const generation = detailGeneration
  if (!ticket || drafting.value) return
  drafting.value = true
  detailError.value = ''
  try {
    const result = await write<Assistance>('/staff/tickets/' + ticket.ticket_no + '/assist','POST')
    if (generation === detailGeneration && result.version === ticket.version) assistant.value = result
  } catch (reason) { if (generation === detailGeneration) detailError.value = messageFor(reason) }
  finally { drafting.value = false }
}
const isOverdue = (ticket: Ticket) => ticket.status !== 'resolved' && !ticket.first_response_at
  && new Date(ticket.first_response_due_at).getTime() <= queueClock.value

async function open(number: string, reset = true) {
  const generation = ++detailGeneration
  detailLoading.value = true
  assistant.value = undefined
  if (selected.value) drafts.set(selected.value.ticket_no, replyText.value)
  if (reset) {
    selected.value = null
    replyText.value = resolution.value = waitingReason.value = feedback.value = detailError.value = ''
    lastReply = null
  }
  try {
    const ticket = await api<Ticket>(`/staff/tickets/${number}`)
    if (generation !== detailGeneration) return
    selected.value = ticket
    if (reset) replyText.value = drafts.get(number) ?? ''
    const incoming = items.value.find(item => item.ticket_no === number)?.last_customer_at
    if (incoming) seen.value[number] = incoming
    assignee.value = ticket.assignee_id ?? ''
    priority.value = ticket.priority
  } catch (reason) {
    if (generation !== detailGeneration) return
    selected.value = null
    if (reset) detailError.value = messageFor(reason)
  } finally {
    if (generation === detailGeneration) detailLoading.value = false
  }
}

function close() {
  if (selected.value) drafts.set(selected.value.ticket_no, replyText.value)
  detailGeneration++
  detailLoading.value = false
  selected.value = null
  detailError.value = ''
}

async function refreshQueue() {
  const number = selected.value?.ticket_no
  await Promise.all([listing.load(), number ? open(number, false) : Promise.resolve()])
}

async function action(action: TicketAction) {
  const ticket = selected.value
  if (!ticket || writing.value) return
  writing.value = true
  detailError.value = feedback.value = ''
  try {
    await write(`/staff/tickets/${ticket.ticket_no}/actions`, 'POST', {
      action, expected_version: ticket.version,
      ...(action === 'assign' ? { assignee_id: assignee.value } : {}),
      ...(action === 'resolve' ? { resolution: resolution.value } : {}),
      ...(action === 'wait_customer' ? { resolution: waitingReason.value } : {}),
      ...(action === 'set_priority' ? { priority: priority.value } : {}),
    })
    feedback.value = {
      claim: '工单已认领。', assign: '工单已指派。', resolve: '工单已结案，处理结果已同步到顾客对话。',
      wait_customer: '已通知顾客补充资料。', reopen: '工单已重新打开。', set_priority: '优先级已更新。',
    }[action]
    if (action === 'resolve') resolution.value = ''
    if (action === 'wait_customer') waitingReason.value = ''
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
  queueTimer = setInterval(() => {
    queueClock.value = Date.now()
    if (!document.hidden && !busy.value && !writing.value && !detailLoading.value) {
      const number = selected.value?.ticket_no
      void listing.load().then(() => {
        if (number && selected.value?.ticket_no === number && !writing.value && !detailLoading.value) {
          const latest = items.value.find(item=>item.ticket_no === number)
          if (latest && unread(latest)) void open(number, false)
        }
      })
    }
  }, 15000)
  if (user.value?.role === 'admin') {
    try { roster.value = (await api<Page<Assignee>>('/staff/ticket-assignees?limit=100')).items }
    catch (reason) { detailError.value = messageFor(reason) }
  }
})
onUnmounted(() => clearInterval(queueTimer))
</script>

<template>
  <header class="page-heading"><div><h1>客服工作台</h1><p>查看待受理工单，跟进人工咨询与售后申请。</p></div><button class="button-secondary" :disabled="busy || writing" @click="refreshQueue">刷新队列</button></header>
  <p v-if="feedback" class="notice" role="status">{{ feedback }}</p>
  <p v-if="detailError" class="error" role="alert">{{ detailError }}</p>
  <div class="desk" :class="{ 'has-editor': selected || detailLoading }">
    <section class="panel" aria-label="工单队列">
      <div class="panel-heading"><h2>工单队列</h2><small>本页新消息 {{ items.filter(unread).length }}</small></div>
      <form class="table-tools" @submit.prevent="listing.search">
        <label class="search"><span class="sr-only">搜索工单</span><input v-model="filters.q" placeholder="输入工单编号" /></label>
        <label><span class="sr-only">工单状态</span><select v-model="filters.status" @change="listing.search"><option value="">全部状态</option><option v-for="(label, key) in ticketStatuses" :key="key" :value="key">{{ label }}</option></select></label>
        <label><span class="sr-only">工单类别</span><select v-model="filters.kind" @change="listing.search"><option value="">全部类别</option><option v-for="(label, key) in ticketKinds" :key="key" :value="key">{{ label }}</option></select></label>
        <label><span class="sr-only">优先级筛选</span><select v-model="filters.priority" @change="listing.search"><option value="">全部优先级</option><option v-for="(label, key) in ticketPriorities" :key="key" :value="key">{{ label }}</option></select></label>
        <label><span class="sr-only">首响筛选</span><select v-model="filters.sla" @change="listing.search"><option value="">全部首响状态</option><option value="overdue">首响已超时</option></select></label>
        <button class="button-secondary">搜索</button>
      </form>
      <p v-if="error" class="error panel-body" role="alert">{{ error }} <button class="button-secondary" :disabled="busy" @click="listing.load()">重试</button></p>
      <LoadingShape v-else-if="busy && !items.length" kind="rows" label="正在加载队列…" />
      <EmptyResult v-else-if="!items.length" text="暂无匹配工单。" :reset="Object.values(filters).some(Boolean)" @reset="listing.reset" />
      <div v-else class="queue-list" aria-label="选择工单">
        <button v-for="ticket in items" :key="ticket.ticket_no" class="button-text queue-entry"
          :aria-current="ticket.ticket_no === selected?.ticket_no" :aria-label="`查看 ${ticket.ticket_no}`" :disabled="writing" @click="open(ticket.ticket_no)">
          <span class="split-line"><strong>{{ ticketKinds[ticket.kind] }}</strong><span class="status" :data-state="ticket.status">{{ ticketStatuses[ticket.status] }}</span></span>
          <span class="mono">{{ ticket.ticket_no }}</span>
          <span class="split-line"><small :class="{ urgent:isOverdue(ticket) }">{{ waitLabel(ticket) }}</small><small>{{ ticketPriorities[ticket.priority] }}</small></span>
          <small v-if="unread(ticket)" class="fresh">● 新消息</small>
        </button>
      </div>
      <div class="table-footer"><span>本页 {{ items.length }} 条</span><div v-if="trail.length > 1 || nextCursor"><button class="button-secondary" :disabled="trail.length < 2 || busy" @click="listing.previous">上一页</button> <button class="button-secondary" :disabled="!nextCursor || busy" @click="listing.next">下一页</button></div></div>
    </section>
    <section v-if="detailLoading || selected" class="panel editor" aria-label="工单详情">
      <header class="panel-heading"><h2 class="mono">{{ selected?.ticket_no ?? '工单详情' }}</h2><button :disabled="writing" class="button-text" @click="close">关闭</button></header>
      <LoadingShape v-if="detailLoading" kind="rows" label="正在加载工单详情…" />
      <template v-else-if="selected">
        <div v-if="!selected.handoff" class="panel-body muted">认领后可查看沟通记录与顾客信息。</div>
        <section v-if="selected.messages?.length" class="ticket-log panel-body" aria-label="沟通记录">
          <h3>沟通记录</h3><article v-for="message in selected.messages" :data-role="message.role" :key="message.id"><small>{{ { customer: '顾客', staff: '人工客服', assistant: '系统' }[message.role] }} · {{ dateTime(message.created_at) }}</small><p class="document-text">{{ message.text }}</p><ChatPhoto v-if="message.attachment_id" :src="`/api/v1/staff/tickets/${selected.ticket_no}/attachments/${message.attachment_id}`" alt="顾客补充的图片凭证" /></article>
        </section>
        <template v-if="selected.status === 'in_progress' || selected.status === 'waiting_customer'">
          <section class="panel-body staff-assist" aria-label="Agent 辅助">
            <div class="split-line"><h3>Agent 辅助</h3><small>{{ assistant?.source === 'model' ? 'AI 草稿' : assistant ? '本地整理 · 模型不可用' : '模板草稿' }} · 发送前请核对</small></div>
            <p v-if="!assistant" class="brief">{{ overview }}</p>
            <button class="button-secondary" :disabled="drafting || writing" @click="generate">{{ drafting ? '正在整理…' : '生成 AI 摘要与回复' }}</button>
            <p v-if="assistant" class="document-text"><strong>会话摘要 · </strong>{{ assistant.summary }}</p>
            <p class="document-text">{{ suggestedReply }}</p>
            <div class="actions"><button type="button" class="button-text" :disabled="writing" @click="appendReply(suggestedReply)">填入回复框</button></div>
          </section>
          <form class="panel-body editor-form logistics-form" @submit.prevent="reply"><details><summary>常用回复</summary><button type="button" v-for="text in snippets" :key="text" class="button-text past" @click="appendReply(text)">{{ text }}</button></details><label>回复顾客<textarea v-model="replyText" required maxlength="2000" rows="3" /></label><button :disabled="writing || !replyText.trim()">发送回复</button></form>
          <form v-if="selected.status === 'in_progress'" class="panel-body editor-form logistics-form" @submit.prevent="action('wait_customer')"><label>需要顾客补充<textarea v-model="waitingReason" required maxlength="2000" rows="2" /></label><button class="button-secondary" :disabled="writing || !waitingReason.trim()">请求补充</button></form>
          <form class="panel-body editor-form logistics-form" @submit.prevent="action('resolve')"><label>处理结果<textarea v-model="resolution" required maxlength="2000" rows="3" /></label><button class="button-secondary" :disabled="writing || !resolution.trim()">确认结案</button></form>
        </template>
        <div v-else-if="selected.status === 'resolved' && selected.resolution" class="panel-body detail-sheet logistics-form"><h3>处理结果</h3><p class="document-text">{{ selected.resolution }}</p><small>结案于 {{ dateTime(selected.resolved_at ?? null) }}</small><div><button class="button-secondary" :disabled="writing" @click="action('reopen')">重新打开工单</button></div></div>
      </template>
    </section>
    <aside v-if="selected && !detailLoading" class="panel customer-facts" aria-label="顾客与工单">
      <header class="panel-heading"><h2>{{ selected.context?.customer || '工单操作' }}</h2></header>
        <div class="panel-body detail-sheet">
          <div class="split-line"><strong>{{ ticketKinds[selected.kind] }}</strong><span class="status" :data-state="selected.status">{{ ticketStatuses[selected.status] }}</span></div>
          <p class="document-text">{{ selected.summary }}</p>
          <dl v-if="selected.handoff" aria-label="交接信息">
            <dt v-if="selected.order_no">已核实订单</dt><dd v-if="selected.order_no">{{ selected.order_no }}<template v-if="selected.handoff.order_status"> · {{ labels[selected.handoff.order_status] }}</template></dd>
            <dt v-if="selected.item_name">申请商品</dt><dd v-if="selected.item_name">{{ selected.item_name }} · {{ selected.item_sku }}</dd>
            <dt v-if="selected.handoff.return_check">退货资格</dt><dd v-if="selected.handoff.return_check">{{ selected.handoff.return_check }}</dd>
            <dt v-if="selected.handoff.tracking_status">物流状态</dt><dd v-if="selected.handoff.tracking_status">{{ selected.handoff.tracking_status }} · {{ dateTime(selected.handoff.tracking_updated_at ?? null) }}</dd>
            <dt v-if="selected.assignee_name">受理人</dt><dd v-if="selected.assignee_name">{{ selected.assignee_name }}</dd>
            <dt>下一步</dt><dd>{{ selected.handoff.next_step }}</dd>
          </dl>
          <ul v-if="selected.evidence?.length" class="chat-citations" aria-label="政策依据"><li v-for="evidence in selected.evidence" :key="evidence.article_key">{{ evidence.title }} · v{{ evidence.version_no }}</li></ul>
          <button v-if="selected.status === 'pending' && user?.role === 'staff'" :disabled="writing" @click="action('claim')">认领工单</button>
          <form v-if="selected.status !== 'resolved' && user?.role === 'admin'" class="editor-form" @submit.prevent="action('assign')"><label>指派客服<select v-model="assignee" required><option value="" disabled>选择客服</option><option v-for="entry in roster" :key="entry.id" :value="entry.id">{{ entry.name }}</option></select></label><button class="button-secondary" :disabled="writing || !assignee">保存指派</button></form>
          <form v-if="selected.handoff && selected.status !== 'resolved'" class="editor-form" @submit.prevent="action('set_priority')"><label>工单优先级<select v-model="priority"><option v-for="(label, key) in ticketPriorities" :key="key" :value="key">{{ label }}</option></select></label><button class="button-secondary" :disabled="writing || priority === selected.priority">保存优先级</button></form>
        </div>
        <div v-if="selected.return_case" class="panel-body logistics-form"><ReturnPanel :key="selected.return_case.id" :record="selected.return_case" :ticket-no="selected.ticket_no" @changed="refreshQueue" /></div>
      <section v-if="selected.context" class="panel-body detail-sheet">
        <h3>关联订单与偏好</h3>
        <p v-if="!selected.order_no" class="muted">此工单未关联订单</p>
        <small v-for="item in selected.context.items" :key="item.name">{{ item.name }} × {{ item.quantity }}</small>
        <strong v-if="selected.context.paid_cents != null">实付 {{ money(selected.context.paid_cents) }}</strong>
        <p v-for="(value,key) in selected.context.preferences" :key="key">{{ selected.context.category }} · {{ prefLabels[key] || key }} {{ key === 'budget_cents' ? money(Number(value)) : value }}</p>
        <small v-if="!Object.keys(selected.context.preferences).length">暂无可用的同品类偏好</small>
        <h3>近期相关工单</h3>
        <small v-if="!selected.context.history.length">没有其他可查看的工单</small>
        <button v-for="past in selected.context.history" :key="past.number" :disabled="writing" class="button-text past" @click="open(past.number)">
          {{ ticketKinds[past.kind] }} · {{ ticketStatuses[past.status] }} · {{ dateTime(past.updated) }}
          <small>{{ past.number }}</small>
        </button>
      </section>
    </aside>
  </div>
</template>

<style scoped>
.desk { display:grid; gap:1rem; grid-template-columns:minmax(0,1fr); align-items:start }
.desk.has-editor { grid-template-columns:minmax(14rem,.84fr) minmax(21rem,1.55fr) minmax(16rem,1fr) }
.desk > * { min-width:0; overflow-wrap:anywhere }
.desk .panel-heading { gap:.45rem; flex-wrap:wrap }
.desk .panel-heading h2 { font-size:1rem }
.queue-list { display:grid; grid-template-columns:repeat(auto-fill,minmax(min(16rem,100%),1fr)); padding:.7rem; gap:.55rem }
.desk .panel button.queue-entry.button-text { display:grid; height:auto; text-align:left; gap:.42rem; padding:.85rem; border-radius:1rem; color:var(--ink); white-space:normal; grid-template-columns:minmax(0,1fr); background:var(--surface-strong); border:1px solid var(--line-strong) }
.desk .panel button.queue-entry.button-text[aria-current=true] { background:var(--tint); border-color:var(--tint-border); box-shadow:var(--edge), var(--shadow-xs) }
.queue-entry .mono { font-size:.75rem; text-align:left; font-weight:500 }
.queue-entry > span { width:100% }
.desk .queue-list .queue-entry:hover { border-color:var(--tint-border); background:var(--tint-soft) }
.desk .queue-entry .split-line { justify-content:space-between; flex-direction:row }
.desk .queue-entry .status { width:auto }
.desk .queue-entry small { font-weight:500 }
.desk .table-tools label { min-width:0 }
.desk .table-tools select { max-width:100% }
.desk .queue-list button { position:relative }
.desk .queue-list button:focus-visible { outline:2px solid var(--focus-ring) }
.desk .brief { font-size:.8rem; color:var(--muted); line-height:1.6 }
.queue-entry small { font-size:.73rem; color:var(--muted-soft) }
.queue-entry .urgent { color:var(--danger) }
.queue-entry .fresh { color:var(--brand); font-weight:650 }
.has-editor .queue-list { grid-template-columns:1fr; max-height:60dvh; overflow-y:auto }
.has-editor .table-tools { display:grid; grid-template-columns:repeat(2,minmax(0,1fr)); gap:.4rem; padding:.65rem }
.has-editor .table-tools :is(label,select,input) { width:100%; min-width:0; font-size:.76rem }
.has-editor .table-tools :is(.search,button) { grid-column:1/-1 }
.desk .table-footer,.desk .split-line { flex-wrap:wrap }
.desk .ticket-log { max-height:22rem; overflow-y:auto; background:var(--surface-panel); grid-template-columns:minmax(0,1fr) }
.ticket-log article { width:fit-content; max-width:94%; border-radius:1rem 1rem 1rem .3rem }
.ticket-log article[data-role=staff] { justify-self:end; background:var(--tint-strong); border-color:var(--tint-border); border-radius:1rem 1rem .3rem 1rem }
.ticket-log article[data-role=assistant] { background:var(--surface-muted); color:var(--muted); font-size:.8rem }
.desk .panel button.button-text.past { display:block; width:100%; text-align:left; height:auto; white-space:normal; margin-top:.4rem }
.desk .past small { display:block }
.customer-facts :deep(dl) { grid-template-columns:auto minmax(0,1fr) }
.customer-facts :deep(.editor-form) { grid-template-columns:minmax(0,1fr) }
.desk .panel-body { padding:1rem; min-width:0 }
.desk summary { cursor:pointer; font-size:.84rem; color:var(--brand) }
@media(max-width:1220px){
  .desk.has-editor { grid-template-columns:minmax(0,1.3fr) minmax(16rem,1fr) }
  .has-editor > :first-child { grid-column:1/-1 }
  .has-editor .queue-list { display:flex; overflow:auto }
  .has-editor .queue-entry { flex:0 0 15rem }
  .has-editor .table-tools { display:flex; flex-wrap:wrap }
  .has-editor .table-tools label { flex:1 1 7rem }
}
@media(max-width:700px){
  .desk.has-editor { grid-template-columns:minmax(0,1fr) }
  .desk .panel-body { padding:.8rem }
}
</style>
