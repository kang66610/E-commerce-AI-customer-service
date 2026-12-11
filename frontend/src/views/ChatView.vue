<script setup lang="ts">
import { PhImage, PhPaperPlaneTilt, PhHeadset, PhChatCircleDots } from '@phosphor-icons/vue'
import { vGlassTrack } from '../glass/track'
import GlassLens from '../components/GlassLens.vue'
import { computed, nextTick, onMounted, onUnmounted, ref, shallowRef, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { api, ApiError } from '../api'
import type { AgentTrace, ChatMessage, Conversation, ConversationDetail, ConversationPage, MessagePage, QueuedMessage, Turn } from '../chat'
import { write } from '../session'
import { ticketKinds, ticketStatuses, type Ticket, type TicketBlock } from '../tickets'
import { dateTime, labels, messageFor, money } from '../workspace'

const route = useRoute()
const router = useRouter()
const conversationId = computed(() => typeof route.params.conversationId === 'string' ? route.params.conversationId : '')
const conversations = shallowRef<Conversation[]>([])
const historyCursor = ref<string | null>(null)
const messages = shallowRef<ChatMessage[]>([])
const activeTurn = ref<string | null>(null)
const failedTurn = shallowRef<Turn | null>(null)
const outbox = shallowRef<QueuedMessage | null>(null)
const draft = ref('')
const timeline = ref<HTMLElement | null>(null)
const composer = ref<HTMLTextAreaElement | null>(null)
const imageInput = ref<HTMLInputElement | null>(null)
const imageFile = shallowRef<File | null>(null)
const imagePreview = ref('')
const sending = ref(false)
const loadingHistory = ref(false)
const loadingConversation = ref(false)
const historyError = ref('')
const conversationError = ref('')
const actionError = ref('')
const pollError = ref('')
const selectedTicket = shallowRef<Ticket | null>(null)
const ticketNumber = ref('')
const ticketText = ref('')
const ticketError = ref('')
const ticketLoading = ref(false)
const sendingTicket = ref(false)
const prompts = ['推荐一款 500 元以内的手表', '帮我查一下物流', '店铺现在有什么优惠？']
const shipmentSources: Record<string, string> = { manual: '后台维护', simulated: '模拟数据' }
const intentLabels: Record<string, string> = { product: '商品推荐', order_tracking: '订单物流', return_policy: '退货资格', return_request: '退货申请', ticket_status: '工单查询', human_handoff: '转人工', faq: '店铺政策', unknown: '待确认' }
const traceStatusLabels: Record<string, string> = { OK: '完成', EMPTY: '无结果', NOT_FOUND: '未找到', NO_EVIDENCE: '无证据', UNAVAILABLE: '暂不可用' }
const actionLabels: Record<string, string> = { general: '转人工', logistics: '物流工单', after_sale: '退货申请' }
const blockLabels: Record<string, string> = { product: '商品卡片', tracking: '物流卡片', ticket: '工单卡片' }
let viewGeneration = 0
let historyGeneration = 0
let ticketGeneration = 0
let currentLoad = Promise.resolve()
let pollTimer: ReturnType<typeof setTimeout> | undefined
let polling = false
let lastTicketReply: { ticket: string; id: string; text: string } | null = null

const title = computed(() => conversations.value.find(entry => entry.conversation_id === conversationId.value)?.title ?? '新对话')
const working = computed(() => Boolean(activeTurn.value) || sending.value)
const canSend = computed(() => !working.value && !outbox.value && !loadingConversation.value && !conversationError.value && Boolean(draft.value.trim() || imageFile.value))
const knownTickets = computed(() => {
  const latest = new Map<string, TicketBlock>()
  for (const message of messages.value) {
    for (const block of message.payload.blocks ?? []) if (block.type === 'ticket') latest.set(block.ticket_no, block)
  }
  return latest
})
const hasOpenTicket = computed(() => [...knownTickets.value.values()].some(ticket => ticket.status !== 'resolved'))

async function refreshHistory(cursor?: string) {
  if (loadingHistory.value && cursor) return
  const generation = ++historyGeneration
  loadingHistory.value = true
  historyError.value = ''
  try {
    const page = await api<ConversationPage>(`/conversations${cursor ? `?cursor=${encodeURIComponent(cursor)}` : ''}`)
    if (generation !== historyGeneration) return
    const merged = cursor ? [...conversations.value, ...page.items] : page.items
    conversations.value = [...new Map(merged.map(item => [item.conversation_id, item])).values()]
    historyCursor.value = page.next_cursor
  } catch (reason) { if (generation === historyGeneration) historyError.value = messageFor(reason) }
  finally { if (generation === historyGeneration) loadingHistory.value = false }
}

async function refreshMessages(id: string, generation: number) {
  let seq = messages.value.at(-1)?.seq ?? 0
  const appended: ChatMessage[] = []
  let more = true
  while (more && generation === viewGeneration) {
    const page = await api<MessagePage>(`/conversations/${id}/messages?after_seq=${seq}&limit=100`)
    appended.push(...page.items)
    seq = page.next_after_seq
    more = page.has_more
  }
  if (generation !== viewGeneration) return
  const last = messages.value.at(-1)?.seq ?? 0
  const fresh = appended.filter(message => message.seq > last)
  if (!fresh.length) return
  messages.value = [...messages.value, ...fresh]
  const open = selectedTicket.value
  if (open && knownTickets.value.get(open.ticket_no)?.status !== open.status) await fetchTicket(open.ticket_no, true)
  await nextTick()
  if (timeline.value) timeline.value.scrollTop = timeline.value.scrollHeight
}

function schedulePoll(delay = activeTurn.value ? 1000 : 10000) {
  clearTimeout(pollTimer)
  if ((activeTurn.value || hasOpenTicket.value) && !document.hidden && !polling) {
    pollTimer = setTimeout(() => { void poll() }, delay)
  }
}

async function poll() {
  const turnId = activeTurn.value
  const id = conversationId.value
  const generation = viewGeneration
  if ((!turnId && !hasOpenTicket.value) || !id || polling || document.hidden) return
  polling = true
  try {
    if (!turnId) {
      await refreshMessages(id, generation)
      if (generation !== viewGeneration) return
      pollError.value = ''
      return
    }
    const turn = await api<Turn>(`/conversations/${id}/turns/${turnId}`)
    if (generation !== viewGeneration) return
    pollError.value = ''
    if (turn.status === 'completed' || turn.status === 'failed') {
      await refreshMessages(id, generation)
      if (generation !== viewGeneration) return
      failedTurn.value = turn.status === 'failed' ? turn : null
      activeTurn.value = null
      void refreshHistory()
    }
  } catch (reason) { if (generation === viewGeneration) pollError.value = messageFor(reason) }
  finally { polling = false; schedulePoll() }
}

async function loadConversation() {
  const id = conversationId.value
  const generation = ++viewGeneration
  closeTicket()
  clearTimeout(pollTimer)
  messages.value = []
  activeTurn.value = null
  failedTurn.value = null
  conversationError.value = ''
  actionError.value = ''
  pollError.value = ''
  loadingConversation.value = Boolean(id)
  if (!id) return
  try {
    const detail = await api<ConversationDetail>(`/conversations/${id}`)
    if (generation !== viewGeneration) return
    if (!conversations.value.some(row => row.conversation_id === id)) conversations.value = [detail, ...conversations.value]
    activeTurn.value = detail.active_turn_id
    failedTurn.value = detail.latest_turn?.status === 'failed' ? detail.latest_turn : null
    await refreshMessages(id, generation)
  } catch (reason) { if (generation === viewGeneration) conversationError.value = messageFor(reason) }
  finally {
    if (generation === viewGeneration) { loadingConversation.value = false; schedulePoll() }
  }
}

async function transmit(message: QueuedMessage) {
  try {
    const turn = await write<Turn>(`/conversations/${message.conversationId}/turns`, 'POST', {
      client_message_id: message.client_message_id, text: message.text, attachment_id: message.attachment_id,
    })
    outbox.value = null
    if (conversationId.value !== message.conversationId) return
    draft.value = ''
    clearImage()
    failedTurn.value = null
    const terminal = turn.status === 'completed' || turn.status === 'failed'
    activeTurn.value = terminal ? null : turn.turn_id
    if (turn.status === 'failed') failedTurn.value = turn
    await refreshMessages(message.conversationId, viewGeneration)
    void refreshHistory()
  } catch (reason) {
    if (reason instanceof ApiError && reason.code === 'TURN_IN_PROGRESS' && typeof reason.details?.turn_id === 'string') {
      outbox.value = null
      if (conversationId.value === message.conversationId) activeTurn.value = reason.details.turn_id
    }
    if (reason instanceof ApiError && reason.status >= 400 && reason.status < 500) outbox.value = null
    if (conversationId.value === message.conversationId) actionError.value = messageFor(reason)
  } finally { schedulePoll() }
}

async function submit(existingImageId?: string) {
  const text = draft.value.trim()
  const image = imageFile.value
  if ((!text && !image && !existingImageId && !outbox.value) || working.value || loadingConversation.value) return
  sending.value = true
  actionError.value = ''
  try {
    if (outbox.value) {
      await transmit(outbox.value)
      return
    }
    let id = conversationId.value
    if (!id) {
      const item = await write<Conversation>('/conversations', 'POST')
      id = item.conversation_id
      conversations.value = [item, ...conversations.value]
      await router.replace({ name: 'customer-chat', params: { conversationId: id } })
      await currentLoad
    }
    let attachmentId = existingImageId
    if (image) {
      const data = new FormData()
      data.append('image', image)
      const attachment = await write<{ attachment_id: string }>(`/conversations/${id}/attachments`, 'POST', data)
      attachmentId = attachment.attachment_id
    }
    const message = { conversationId: id, client_message_id: crypto.randomUUID(), text, attachment_id: attachmentId }
    outbox.value = message
    await transmit(message)
  } catch (reason) { actionError.value = messageFor(reason) }
  finally { sending.value = false }
}

function retryFailed() {
  const message = messages.value.find(item => item.id === failedTurn.value?.user_message_id)
  if (message) {
    clearImage()
    draft.value = message.text
    void submit(message.attachment_id ?? undefined)
  }
}

function clearImage() {
  if (imagePreview.value) URL.revokeObjectURL(imagePreview.value)
  imagePreview.value = ''
  imageFile.value = null
  if (imageInput.value) imageInput.value.value = ''
}

function pickImage(event: Event) {
  const input = event.target as HTMLInputElement
  const file = input.files?.[0]
  if (!file) return
  if (file.size > 5 * 1024 * 1024 || (file.type && !['image/jpeg', 'image/png', 'image/webp'].includes(file.type))) {
    actionError.value = '请选择 5 MB 以内的 JPG、PNG 或 WebP 图片。'
    input.value = ''
    return
  }
  clearImage()
  actionError.value = ''
  imageFile.value = file
  imagePreview.value = URL.createObjectURL(file)
}

async function fetchTicket(number: string, refresh = false) {
  const id = conversationId.value
  const generation = ++ticketGeneration
  if (!refresh) {
    selectedTicket.value = null
    ticketNumber.value = number
    ticketText.value = ticketError.value = ''
    lastTicketReply = null
    ticketLoading.value = true
  }
  try {
    const detail = await api<Ticket>(`/tickets/${number}`)
    if (generation === ticketGeneration && detail.conversation_id === id) selectedTicket.value = detail
  } catch (reason) { if (generation === ticketGeneration) ticketError.value = messageFor(reason) }
  finally { if (generation === ticketGeneration) ticketLoading.value = false }
}

function closeTicket() {
  ticketGeneration++
  ticketNumber.value = ''
  selectedTicket.value = null
  ticketLoading.value = false
  ticketText.value = ticketError.value = ''
  lastTicketReply = null
}

async function sendTicketReply() {
  const ticket = selectedTicket.value
  const text = ticketText.value.trim()
  if (!ticket || ticket.status === 'resolved' || !text || sendingTicket.value) return
  if (lastTicketReply?.ticket !== ticket.ticket_no || lastTicketReply.text !== text) {
    lastTicketReply = { ticket: ticket.ticket_no, text, id: crypto.randomUUID() }
  }
  const generation = viewGeneration
  sendingTicket.value = true
  ticketError.value = ''
  try {
    await write(`/tickets/${ticket.ticket_no}/replies`, 'POST', { request_id: lastTicketReply.id, text })
    if (generation !== viewGeneration) return
    ticketText.value = ''
    lastTicketReply = null
    await refreshMessages(conversationId.value, generation)
  } catch (reason) {
    if (generation === viewGeneration) {
      ticketError.value = messageFor(reason)
      if (reason instanceof ApiError && reason.status === 409) await fetchTicket(ticket.ticket_no, true)
    }
  } finally { sendingTicket.value = false }
}

function newConversation() {
  draft.value = ''
  outbox.value = null
  clearImage()
  void router.push({ name: 'customer-chat', params: { conversationId: '' } }).then(() => composer.value?.focus())
}

function prompt(text: string) { draft.value = text; void submit() }
function visibilityChanged() { schedulePoll(0) }
function formatMs(value?: number) { return value === undefined ? '—' : value >= 1000 ? `${(value / 1000).toFixed(1)}s` : `${value}ms` }
function traceSummary(trace?: AgentTrace) {
  if (!trace) return ''
  const parts = [trace.router === 'model' ? '模型识别' : trace.router === 'fallback' ? '规则兜底' : '规则识别']
  if (trace.nodes?.length) parts.push(`${trace.nodes.length} 个工具`)
  if (trace.elapsed_ms !== undefined) parts.push(formatMs(trace.elapsed_ms))
  return parts.join(' · ')
}
function traceStatus(value: string) { return traceStatusLabels[value] ?? value }
function traceState(value: string) { return value === 'OK' ? 'active' : value === 'UNAVAILABLE' ? 'exception' : 'pending' }
function actionLabel(value?: string | null) { return value ? actionLabels[value] ?? value : '' }

watch(conversationId, (_id, previous) => {
  if (previous) {
    draft.value = ''
    outbox.value = null
    clearImage()
  }
  currentLoad = loadConversation()
}, { immediate: true, flush: 'sync' })
watch(() => route.query.prompt, (value) => {
  if (typeof value === 'string' && value) draft.value = value
}, { immediate: true })
onMounted(() => { void refreshHistory(); document.addEventListener('visibilitychange', visibilityChanged) })
onUnmounted(() => {
  viewGeneration++
  historyGeneration++
  activeTurn.value = null
  messages.value = []
  closeTicket()
  clearImage()
  clearTimeout(pollTimer)
  document.removeEventListener('visibilitychange', visibilityChanged)
})
</script>

<template>
  <header class="page-heading">
    <div><h1>在线客服</h1><p>查询商品、订单物流和店铺政策，可以在一条消息里提出多个问题。</p></div>
    <button :disabled="sending" @click="newConversation">＋ 新对话</button>
  </header>
  <div class="chat-layout" :aria-busy="loadingHistory || loadingConversation">
    <section class="panel chat-history" aria-label="历史会话">
      <div class="panel-heading"><h2>历史会话</h2></div>
      <p v-if="historyError" class="error panel-body" role="alert">{{ historyError }}</p>
      <p v-else-if="!conversations.length" class="panel-body muted">{{ loadingHistory ? '正在加载…' : '还没有历史会话。' }}</p>
      <div v-else v-glass-track class="chat-history-links glass-track">
        <RouterLink v-for="item in conversations" :key="item.conversation_id" :to="{ name: 'customer-chat', params: { conversationId: item.conversation_id } }"
          :class="{ selected: item.conversation_id === conversationId }" @click="draft = ''; outbox = null; clearImage()">
          <strong>{{ item.title }}</strong><small>{{ dateTime(item.last_message_at ?? item.created_at) }}</small>
        </RouterLink>
      </div>
      <div v-if="historyCursor" class="table-footer"><button class="button-text" :disabled="loadingHistory" @click="refreshHistory(historyCursor)">更多会话</button></div>
    </section>
    <section class="panel chat-panel" aria-label="客服对话">
      <div class="panel-heading"><h2>{{ title }}</h2></div>
      <div ref="timeline" class="chat-timeline" role="log" aria-label="对话消息">
        <p v-if="conversationError" class="error" role="alert">{{ conversationError }} <button class="button-text" @click="loadConversation">重新加载</button></p>
        <p v-else-if="loadingConversation" class="muted" role="status">正在加载对话…</p>
        <div v-else-if="!messages.length" class="chat-welcome">
          <span class="chat-emblem" aria-hidden="true"><PhChatCircleDots :size="32" weight="duotone" /></span>
          <h3>你好，需要查什么？</h3>
          <div class="chat-prompts"><button v-for="example in prompts" :key="example" class="button-secondary" :disabled="working" @click="prompt(example)">{{ example }}</button></div>
        </div>
        <article v-for="message in messages" :key="message.id" class="chat-message" :class="message.role === 'customer' ? 'chat-customer' : 'chat-agent'">
          <small>{{ { customer: '你', assistant: '千姬客服', staff: '人工客服' }[message.role] }}</small>
          <img v-if="message.attachment_id" class="chat-photo" :src="`/api/v1/conversations/${conversationId}/attachments/${message.attachment_id}`" alt="已发送的商品图片" loading="lazy" />
          <p v-if="message.text" class="document-text">{{ message.text }}</p>
          <div v-if="message.payload.blocks?.length" class="chat-blocks">
            <div v-for="block in message.payload.blocks" :key="block.type === 'product' ? block.sku : block.type === 'tracking' ? block.order_no : block.ticket_no" class="chat-block">
              <template v-if="block.type === 'product'"><div class="split-line"><strong>{{ block.name }}</strong><strong class="numeric">{{ money(block.price_cents) }}</strong></div><small>{{ block.category }} · {{ block.sku }} · {{ block.in_stock ? '有库存' : '缺货' }}</small></template>
              <template v-else-if="block.type === 'tracking'"><div class="split-line"><strong class="mono">{{ block.order_no }}</strong><span class="status" :data-state="block.status">{{ labels[block.status] }}</span></div>
                <small>{{ block.carrier }} · <span class="mono">{{ block.tracking_no }}</span></small>
                <div v-if="block.last_location">最新节点 {{ block.last_location }}</div><div v-if="block.eta_at">预计送达 {{ dateTime(block.eta_at) }}</div>
                <small>更新于 {{ dateTime(block.last_event_at ?? block.synced_at) }}<template v-if="block.source"> · 来源 {{ shipmentSources[block.source] ?? block.source }}</template></small>
              </template>
              <template v-else>
                <div class="split-line"><strong>{{ ticketKinds[block.kind] }}</strong><span class="status" :data-state="knownTickets.get(block.ticket_no)?.status ?? block.status">{{ ticketStatuses[knownTickets.get(block.ticket_no)?.status ?? block.status] }}</span></div>
                <div class="split-line"><small class="mono">{{ block.ticket_no }}</small><button class="button-text" :aria-label="`查看工单 ${block.ticket_no}`" @click="fetchTicket(block.ticket_no)">工单详情</button></div>
              </template>
            </div>
          </div>
          <ul v-if="message.payload.citations?.length" class="chat-citations" aria-label="政策来源">
            <li v-for="citation in message.payload.citations" :key="`${citation.article_key}:${citation.version_no}`">{{ citation.title }} · v{{ citation.version_no }}<span v-if="citation.effective_from"> · 生效于 {{ dateTime(citation.effective_from) }}</span></li>
          </ul>
          <details v-if="message.role === 'assistant' && message.payload.trace" class="agent-trace">
            <summary>Agent 处理轨迹 <small>{{ traceSummary(message.payload.trace) }}</small></summary>
            <div class="agent-trace-body">
              <div class="trace-row"><span>识别意图</span><div class="trace-chips">
                <span v-for="intent in message.payload.trace?.intents ?? []" :key="intent" class="trace-chip">{{ intentLabels[intent] ?? intent }}</span>
              </div></div>
              <div class="trace-row"><span>路由</span><div>{{ message.payload.trace?.router === 'model' ? '模型识别' : message.payload.trace?.router === 'fallback' ? '规则兜底' : '规则识别' }} · {{ formatMs(message.payload.trace?.router_ms) }}</div></div>
              <div v-if="message.payload.trace?.nodes?.length" class="trace-row"><span>工具调用</span><div class="trace-nodes">
                <div v-for="node in message.payload.trace?.nodes ?? []" :key="node.node" class="trace-node">
                  <span>{{ node.label }}</span>
                  <span class="status" :data-state="traceState(node.status)">{{ traceStatus(node.status) }}</span>
                  <small>{{ formatMs(node.elapsed_ms) }}</small>
                </div>
              </div></div>
              <div class="trace-row"><span>结果</span><div class="trace-chips">
                <span class="trace-chip">引用 {{ message.payload.trace?.evidence_count ?? 0 }} 条</span>
                <span v-for="type in message.payload.trace?.block_types ?? []" :key="type" class="trace-chip">{{ blockLabels[type] ?? type }}</span>
                <span v-if="message.payload.trace?.action" class="trace-chip">{{ actionLabel(message.payload.trace.action) }}</span>
                <span v-if="message.payload.trace?.ticket_no" class="trace-chip mono">{{ message.payload.trace.ticket_no }}</span>
              </div></div>
              <div class="trace-row"><span>总耗时</span><div>{{ formatMs(message.payload.trace?.elapsed_ms) }}<template v-if="message.payload.trace?.attempt"> · 第 {{ message.payload.trace.attempt }} 次尝试</template></div></div>
            </div>
          </details>
        </article>
        <p v-if="working" class="chat-working" role="status">正在查询…</p>
        <p v-if="pollError" class="error" role="alert">{{ pollError }} 正在尝试重新连接。</p>
        <p v-if="failedTurn" class="error" role="alert">这条消息处理失败。 <button class="button-text" :disabled="working" @click="retryFailed">重新发送</button></p>
      </div>
      <section v-if="ticketNumber" class="panel-body chat-ticket-detail" aria-label="顾客工单详情">
        <div class="split-line"><h3 class="mono">{{ ticketNumber }}</h3><button :disabled="sendingTicket" class="button-text" @click="closeTicket">关闭工单详情</button></div>
        <p v-if="ticketLoading" class="muted" role="status">正在加载工单…</p>
        <p v-if="ticketError" class="error" role="alert">{{ ticketError }}</p>
        <template v-if="selectedTicket">
          <div class="split-line"><span>{{ ticketKinds[selectedTicket.kind] }}</span><span class="status" :data-state="selectedTicket.status">{{ ticketStatuses[selectedTicket.status] }}</span></div>
          <p v-if="selectedTicket.assignee_name" class="muted">受理人 {{ selectedTicket.assignee_name }}</p>
          <p v-if="selectedTicket.resolution" class="document-text">{{ selectedTicket.resolution }}</p>
          <form v-else class="editor-form" @submit.prevent="sendTicketReply"><label>补充工单信息<textarea v-model="ticketText" maxlength="2000" rows="2" required /></label><button class="button-secondary" :disabled="sendingTicket || !ticketText.trim()">提交补充</button></form>
        </template>
      </section>
      <form class="chat-composer" @submit.prevent="submit()">
        <p v-if="actionError" class="error" role="alert">{{ actionError }} <button v-if="outbox && !activeTurn" type="button" class="button-text" :disabled="sending" @click="submit()">重试提交</button><button v-else-if="conversationId && !activeTurn && !imageFile" type="button" class="button-text" @click="loadConversation">重新加载</button></p>
        <div v-if="imagePreview" class="chat-image-draft"><img :src="imagePreview" alt="待发送的商品图片" /><button type="button" class="button-text" :disabled="sending || Boolean(outbox)" @click="clearImage">移除图片</button></div>
        <input ref="imageInput" type="file" class="chat-image-input" accept="image/jpeg,image/png,image/webp" aria-label="选择商品图片" tabindex="-1" @change="pickImage" />
        <label for="chat-message" class="sr-only">客服消息</label>
        <textarea id="chat-message" ref="composer" v-model="draft" rows="2" maxlength="2000" placeholder="例如：帮我查 ORD001 物流，再看看有什么优惠" :readonly="sending || Boolean(outbox)" @keydown.ctrl.enter.prevent="canSend && submit()" />
        <div class="split-line">
          <small>{{ draft.length }} / 2000</small>
          <div class="actions">
            <button type="button" class="button-text" :disabled="working || loadingConversation || Boolean(outbox)" @click="imageInput?.click()">
              <PhImage :size="18" aria-hidden="true" />添加图片
            </button>
            <button type="button" class="button-text" :disabled="working || loadingConversation || Boolean(outbox) || Boolean(imageFile)" @click="prompt('转人工')">
              <PhHeadset :size="18" aria-hidden="true" />转人工
            </button>
            <button class="lens-host send-button" :disabled="!canSend">
              <GlassLens />发送<PhPaperPlaneTilt :size="18" weight="fill" aria-hidden="true" />
            </button>
          </div>
        </div>
      </form>
    </section>
  </div>
</template>
