<script setup lang="ts">
import { PhImage, PhPaperPlaneTilt, PhHeadset, PhChatCircleDots, PhSparkle } from '@phosphor-icons/vue'
import { vGlassTrack } from '../glass/track'
import GlassLens from '../components/GlassLens.vue'
import ReturnPanel from '../components/ReturnPanel.vue'
import { computed, nextTick, onMounted, onUnmounted, ref, shallowRef, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { api, ApiError } from '../api'
import type { AgentTrace, ChatMessage, Conversation, ConversationDetail, ConversationPage, LiveTrace, MessagePage, PlanningTrace, QueuedMessage, StreamNode, StreamPlan, Turn } from '../chat'
import ChatTaskPlan from '../components/ChatTaskPlan.vue'
import { user, write } from '../session'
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
const ticketPhoto = shallowRef<File | null>(null)
const linkedTickets = shallowRef(new Map<string, Ticket>())
const ticketError = ref('')
const ticketLoading = ref(false)
const sendingTicket = ref(false)
const prompts = ['推荐一款 500 元以内的手表', '帮我查一下物流', '店铺现在有什么优惠？']
const shipmentSources: Record<string, string> = { manual: '后台维护', easypost: 'EasyPost' }
const intentLabels: Record<string, string> = { product: '商品推荐', order_tracking: '订单物流', order_payment: '订单实付', return_policy: '退货资格', return_request: '退货申请', exchange_request: '换货申请', ticket_status: '工单查询', human_handoff: '转人工', faq: '店铺政策', smalltalk: '问候', unknown: '待确认', dynamic_plan: '动态任务规划', cancel_order: '取消订单', modify_address: '修改地址', refund_request: '申请退款' }
const planningLabels: Record<string, string> = { purchase: '定位历史订单商品', exchange_eligibility: '核对换货初步条件', return_eligibility: '核对退货资格', alternatives: '比较同类商品' }
const traceStatusLabels: Record<string, string> = { OK: '完成', EMPTY: '无结果', NOT_FOUND: '未找到', NO_EVIDENCE: '无证据', UNAVAILABLE: '暂不可用' }
const actionLabels: Record<string, string> = { general: '转人工', logistics: '物流工单', after_sale: '退货申请', cancel_order: '取消订单', modify_shipping_address: '修改地址', request_refund: '退款申请' }
const blockLabels: Record<string, string> = { product: '商品卡片', tracking: '物流卡片', ticket: '工单卡片', action: '操作结果卡片' }
const actionStatusLabels: Record<string, string> = { cancelled: '已取消', updated: '已更新', submitted: '待审核' }
let viewGeneration = 0
let historyGeneration = 0
let ticketGeneration = 0
let currentLoad = Promise.resolve()
let pollTimer: ReturnType<typeof setTimeout> | undefined
let polling = false
let lastTicketReply: { ticket: string; id: string; text: string; file: File | null; attachmentId?: string } | null = null
let eventSource: EventSource | null = null
let revealTimer: number | null = null
let revealQueue = ''
let revealDone = false
const REVEAL_INTERVAL_MS = 30
const live = shallowRef<LiveTrace | null>(null)
const avatarLetter = computed(() => user.value?.display_name?.trim().charAt(0) || '你')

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
const hasTickets = computed(() => knownTickets.value.size > 0)

function ticketStatus(block: TicketBlock) {
  return linkedTickets.value.get(block.ticket_no)?.status ?? knownTickets.value.get(block.ticket_no)?.status ?? block.status
}

async function refreshTickets(id: string, generation: number) {
  if (!hasTickets.value || generation !== viewGeneration) return
  const page = await api<{ items: Ticket[] }>(`/conversations/${id}/tickets`)
  if (generation !== viewGeneration) return
  const next = new Map(page.items.map(ticket => [ticket.ticket_no, ticket]))
  linkedTickets.value = next
  const selected = selectedTicket.value
  const current = selected && next.get(selected.ticket_no)
  if (current && current.updated_at !== selected?.updated_at) await fetchTicket(current.ticket_no, true)
}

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
  await nextTick()
  if (timeline.value) timeline.value.scrollTop = timeline.value.scrollHeight
}

function schedulePoll(delay = activeTurn.value ? 1000 : 10000) {
  clearTimeout(pollTimer)
  if ((activeTurn.value || hasTickets.value) && !document.hidden && !polling) {
    pollTimer = setTimeout(() => { void poll() }, delay)
  }
}

async function poll() {
  const turnId = activeTurn.value
  const id = conversationId.value
  const generation = viewGeneration
  if ((!turnId && !hasTickets.value) || !id || polling || document.hidden) return
  polling = true
  try {
    if (!turnId) {
      await refreshMessages(id, generation)
      await refreshTickets(id, generation)
      if (generation !== viewGeneration) return
      pollError.value = ''
      return
    }
    const turn = await api<Turn>(`/conversations/${id}/turns/${turnId}`)
    if (generation !== viewGeneration) return
    pollError.value = ''
    if (turn.status === 'completed' || turn.status === 'failed') {
      if (turn.status === 'completed' && (revealQueue || revealTimer !== null)) {
        schedulePoll()
        return
      }
      await refreshMessages(id, generation)
      if (generation !== viewGeneration) return
      closeStream()
      clearReveal()
      live.value = null
      failedTurn.value = turn.status === 'failed' ? turn : null
      activeTurn.value = null
      void refreshHistory()
    }
  } catch (reason) { if (generation === viewGeneration) pollError.value = messageFor(reason) }
  finally { polling = false; schedulePoll() }
}

function closeStream() {
  eventSource?.close()
  eventSource = null
}

function clearReveal() {
  if (revealTimer !== null) {
    window.clearInterval(revealTimer)
    revealTimer = null
  }
  revealQueue = ''
  revealDone = false
}

function finishStream() {
  if (!live.value) {
    closeStream()
    return
  }
  clearReveal()
  closeStream()
  if (!live.value.planning) live.value = null
  void poll()
}

function startReveal() {
  if (revealTimer !== null || !live.value) return
  if (window.matchMedia('(prefers-reduced-motion: reduce)').matches) {
    live.value = { ...live.value, text: live.value.text + revealQueue }
    revealQueue = ''
    if (revealDone) finishStream()
    return
  }
  revealTimer = window.setInterval(() => {
    if (!live.value) {
      clearReveal()
      return
    }
    if (!revealQueue) {
      if (revealDone) finishStream()
      else clearReveal()
      return
    }
    const step = revealQueue.length > 320 ? 2 : 1
    const piece = revealQueue.slice(0, step)
    revealQueue = revealQueue.slice(step)
    live.value = { ...live.value, text: live.value.text + piece }
    void nextTick().then(() => { if (timeline.value) timeline.value.scrollTop = timeline.value.scrollHeight })
  }, REVEAL_INTERVAL_MS)
}

function openStream(turnId: string) {
  closeStream()
  clearReveal()
  const id = conversationId.value
  if (!id) return
  const generation = viewGeneration
  const emptyTrace = (attempt: number): LiveTrace => ({ intents: [], router: 'rules', planned: [], nodes: [], text: '', attempt })
  live.value = emptyTrace(0)
  const source = new EventSource(`/api/v1/conversations/${id}/turns/${turnId}/events`)
  eventSource = source
  const patch = (fn: (value: LiveTrace) => LiveTrace) => {
    if (generation !== viewGeneration || eventSource !== source || !live.value) return
    live.value = fn(live.value)
    void nextTick().then(() => { if (timeline.value) timeline.value.scrollTop = timeline.value.scrollHeight })
  }
  source.addEventListener('attempt', (event) => {
    const data = JSON.parse((event as MessageEvent).data) as { attempt: number }
    patch(value => value.attempt === data.attempt ? value : emptyTrace(data.attempt))
  })
  source.addEventListener('plan', (event) => {
    const data = JSON.parse((event as MessageEvent).data) as StreamPlan | { planning: PlanningTrace }
    if ('planning' in data) {
      patch(value => ({ ...value, planning: data.planning }))
      return
    }
    patch(value => ({ ...value, intents: data.intents, router: data.router, planned: data.nodes }))
  })
  source.addEventListener('node', (event) => {
    const data = JSON.parse((event as MessageEvent).data) as StreamNode
    patch(value => ({ ...value, nodes: [...value.nodes, data] }))
  })
  source.addEventListener('delta', (event) => {
    const data = JSON.parse((event as MessageEvent).data) as { text: string }
    revealQueue += data.text
    startReveal()
  })
  source.addEventListener('done', () => {
    if (generation !== viewGeneration || eventSource !== source) return
    revealDone = true
    closeStream()
    if (!revealQueue) finishStream()
  })
  source.onerror = () => {
    if (generation !== viewGeneration || eventSource !== source) return
    schedulePoll(0)
  }
}

const liveNodes = computed(() => {
  const value = live.value
  if (!value) return []
  const done = new Map(value.nodes.map(node => [node.node, node]))
  return value.planned.map((plan, index) => {
    const finished = done.get(plan.node)
    if (finished) return { ...finished, state: 'done' }
    return { node: plan.node, label: plan.label, status: '', elapsed_ms: undefined, state: index === value.nodes.length ? 'running' : 'waiting' }
  })
})
const liveSummary = computed(() => {
  const value = live.value
  if (!value) return ''
  const router = value.router === 'model' ? '模型识别' : value.router === 'fallback' ? '规则兜底' : '规则识别'
  const total = value.planned.length || value.nodes.length
  return `${router} · ${value.nodes.length}/${total} 个工具`
})

async function loadConversation() {
  const id = conversationId.value
  const generation = ++viewGeneration
  closeTicket()
  closeStream()
  clearReveal()
  live.value = null
  clearTimeout(pollTimer)
  messages.value = []
  linkedTickets.value = new Map()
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
    if (detail.active_turn_id) openStream(detail.active_turn_id)
    await refreshMessages(id, generation)
    await refreshTickets(id, generation)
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
    if (!terminal) openStream(turn.turn_id)
    await refreshMessages(message.conversationId, viewGeneration)
    void refreshHistory()
  } catch (reason) {
    if (reason instanceof ApiError && reason.code === 'TURN_IN_PROGRESS' && typeof reason.details?.turn_id === 'string') {
      outbox.value = null
      if (conversationId.value === message.conversationId) {
        activeTurn.value = reason.details.turn_id
        openStream(reason.details.turn_id)
      }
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
  const generation = ++ticketGeneration
  if (!refresh) {
    selectedTicket.value = null
    ticketNumber.value = number
    ticketText.value = ticketError.value = ''
    ticketPhoto.value = null
    lastTicketReply = null
    ticketLoading.value = true
  }
  try {
    const detail = await api<Ticket>(`/tickets/${number}`)
    if (generation === ticketGeneration) selectedTicket.value = detail
  } catch (reason) { if (generation === ticketGeneration) ticketError.value = messageFor(reason) }
  finally { if (generation === ticketGeneration) ticketLoading.value = false }
}

function closeTicket() {
  ticketGeneration++
  ticketNumber.value = ''
  selectedTicket.value = null
  ticketLoading.value = false
  ticketText.value = ticketError.value = ''
  ticketPhoto.value = null
  lastTicketReply = null
}

async function sendTicketReply() {
  const ticket = selectedTicket.value
  const text = ticketText.value.trim()
  const file = ticketPhoto.value
  if (!ticket || ticket.status === 'resolved' || (!text && !file) || sendingTicket.value) return
  if (lastTicketReply?.ticket !== ticket.ticket_no || lastTicketReply.text !== text || lastTicketReply.file !== file) {
    lastTicketReply = { ticket: ticket.ticket_no, text, file, id: crypto.randomUUID() }
  }
  const pending = lastTicketReply
  const generation = viewGeneration
  sendingTicket.value = true
  ticketError.value = ''
  try {
    if (file && !pending.attachmentId) {
      const form = new FormData()
      form.append('image', file)
      const uploaded = await write<{ attachment_id: string }>(`/conversations/${ticket.conversation_id}/attachments`, 'POST', form)
      pending.attachmentId = uploaded.attachment_id
    }
    await write(`/tickets/${ticket.ticket_no}/replies`, 'POST', { request_id: pending.id, text, attachment_id: pending.attachmentId })
    if (generation !== viewGeneration) return
    ticketText.value = ''
    ticketPhoto.value = null
    lastTicketReply = null
    await refreshMessages(conversationId.value, generation)
    if (generation === viewGeneration) await refreshTickets(conversationId.value, generation)
  } catch (reason) {
    if (generation === viewGeneration) {
      ticketError.value = messageFor(reason)
      if (reason instanceof ApiError && reason.status === 409) await fetchTicket(ticket.ticket_no, true)
    }
  } finally { sendingTicket.value = false }
}

function pickTicketPhoto(event: Event) {
  const input = event.target as HTMLInputElement
  const file = input.files?.[0]
  input.value = ''
  if (!file) return
  if (file.size > 5 * 1024 * 1024 || (file.type && !['image/jpeg', 'image/png', 'image/webp'].includes(file.type))) {
    ticketError.value = '请选择 5 MB 以内的 JPG、PNG 或 WebP 图片。'
    return
  }
  ticketPhoto.value = file
  ticketError.value = ''
}

async function reopenTicket() {
  const ticket = selectedTicket.value
  const generation = viewGeneration
  if (!ticket || sendingTicket.value) return
  sendingTicket.value = true
  ticketError.value = ''
  try {
    await write(`/tickets/${ticket.ticket_no}/reopen`, 'POST', { expected_version: ticket.version })
    if (generation !== viewGeneration) return
    await refreshMessages(conversationId.value, generation)
    await refreshTickets(conversationId.value, generation)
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

async function refreshReturnCase() {
  const id = conversationId.value
  const generation = viewGeneration
  await refreshMessages(id, generation)
  await refreshTickets(id, generation)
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
function retrievalMode(value?: string) { return value === 'hybrid' ? '混合检索' : value === 'legacy' ? '关键词检索' : '检索' }
function retrievalTiming(trace: { timings?: Record<string, number> }) {
  return formatMs(trace.timings?.total_ms)
}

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
  closeStream()
  clearReveal()
  live.value = null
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
        <div v-for="message in messages" :key="message.id" class="chat-row" :class="message.role === 'customer' ? 'row-customer' : 'row-agent'">
          <span class="chat-avatar" :data-role="message.role" aria-hidden="true">
            <template v-if="message.role === 'customer'">{{ avatarLetter }}</template>
            <PhHeadset v-else-if="message.role === 'staff'" :size="20" weight="duotone" />
            <PhSparkle v-else :size="20" weight="duotone" />
          </span>
          <article class="chat-message" :class="message.role === 'customer' ? 'chat-customer' : 'chat-agent'">
          <small v-if="message.role !== 'customer'">{{ { customer: '你', assistant: '千姬客服', staff: '人工客服' }[message.role] }}</small>
          <ChatTaskPlan v-if="message.payload.trace?.planning?.plan_steps?.length"
            :steps="message.payload.trace.planning.plan_steps" :historical="messages.at(-1)?.id !== message.id || working" />
          <img v-if="message.attachment_id" class="chat-photo" :src="`/api/v1/conversations/${conversationId}/attachments/${message.attachment_id}`" alt="已发送的商品图片" loading="lazy" />
          <p v-if="message.text" class="document-text">{{ message.text }}</p>
          <div v-if="message.payload.blocks?.length" class="chat-blocks">
            <div v-for="block in message.payload.blocks" :key="block.type === 'product' ? block.sku : block.type === 'tracking' ? block.order_no : block.type === 'action' ? `${block.action}:${block.order_no}` : block.ticket_no" class="chat-block">
              <template v-if="block.type === 'product'"><div class="split-line"><strong>{{ block.name }}</strong><strong class="numeric">{{ money(block.price_cents) }}</strong></div><small>{{ block.category }} · {{ block.sku }} · {{ block.in_stock ? '有库存' : '缺货' }}</small></template>
              <template v-else-if="block.type === 'tracking'"><div class="split-line"><strong class="mono">{{ block.order_no }}</strong><span class="status" :data-state="block.status">{{ labels[block.status] }}</span></div>
                <small>{{ block.carrier }} · <span class="mono">{{ block.tracking_no }}</span></small>
                <div v-if="block.last_location">最新节点 {{ block.last_location }}</div><div v-if="block.eta_at">预计送达 {{ dateTime(block.eta_at) }}</div>
                <small>轨迹更新于 {{ dateTime(block.last_event_at ?? block.synced_at) }}<template v-if="shipmentSources[block.source]"> · {{ shipmentSources[block.source] }}</template><template v-if="block.provider_mode === 'test'"> · 物流信息待核实</template></small>
              </template>
              <template v-else-if="block.type === 'action'">
                <div class="split-line">
                  <strong v-if="block.action === 'cancel_order'">订单已取消</strong>
                  <strong v-else-if="block.action === 'modify_shipping_address'">收货地址已更新</strong>
                  <strong v-else>退款申请已提交</strong>
                  <span class="status" :data-state="block.status">{{ actionStatusLabels[block.status] ?? block.status }}</span>
                </div>
                <small class="mono">{{ block.order_no }}</small>
                <div v-if="block.address" class="document-text">{{ block.address }}</div>
                <div v-if="block.ticket_no" class="split-line"><small class="mono">{{ block.ticket_no }}</small><button class="button-text" :aria-label="`查看工单 ${block.ticket_no}`" @click="block.ticket_no && fetchTicket(block.ticket_no)">工单详情</button></div>
              </template>
              <template v-else>
                <div class="split-line"><strong>{{ ticketKinds[block.kind] }}</strong><span class="status" :data-state="ticketStatus(block)">{{ ticketStatuses[ticketStatus(block)] }}</span></div>
                <div class="split-line"><small class="mono">{{ block.ticket_no }}</small><button class="button-text" :aria-label="`查看工单 ${block.ticket_no}`" @click="fetchTicket(block.ticket_no)">工单详情</button></div>
              </template>
            </div>
          </div>
          <ul v-if="message.payload.citations?.length" class="chat-citations" aria-label="政策来源">
            <li v-for="citation in message.payload.citations" :key="citation.version_id ?? `${citation.article_key}:${citation.version_no}`">{{ citation.title }} · v{{ citation.version_no }}<span v-if="citation.category"> · {{ citation.category }}</span><span v-if="citation.effective_from"> · 生效于 {{ dateTime(citation.effective_from) }}</span></li>
          </ul>
          <details v-if="message.role === 'assistant' && message.payload.trace" class="agent-trace">
            <summary>Agent 处理轨迹 <small>{{ traceSummary(message.payload.trace) }}</small></summary>
            <div class="agent-trace-body">
              <div class="trace-row"><span>识别意图</span><div class="trace-chips">
                <span v-for="intent in message.payload.trace?.intents ?? []" :key="intent" class="trace-chip">{{ intentLabels[intent] ?? intent }}</span>
              </div></div>
              <div class="trace-row"><span>路由</span><div>{{ message.payload.trace?.planning ? '动态规划' : message.payload.trace?.router === 'model' ? '模型识别' : message.payload.trace?.router === 'fallback' ? '规则兜底' : '规则识别' }} · {{ formatMs(message.payload.trace?.router_ms) }}</div></div>
              <div v-if="message.payload.trace?.retrieval" class="trace-row"><span>知识检索</span><div>{{ retrievalMode(message.payload.trace.retrieval.mode) }} · {{ message.payload.trace.retrieval.hit ? '命中证据' : '未命中' }} · {{ retrievalTiming(message.payload.trace.retrieval) }}<small v-if="message.payload.trace.retrieval.rewritten_query">改写：{{ message.payload.trace.retrieval.rewritten_query }}</small></div></div>
              <div v-if="message.payload.trace?.planning?.executed?.length && !message.payload.trace.planning.plan_steps?.length" class="trace-row"><span>规划步骤</span><div class="trace-chips">
                <span v-for="step in message.payload.trace.planning.executed" :key="step" class="trace-chip">{{ planningLabels[step] ?? step }}</span>
              </div></div>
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
        </div>
        <div v-if="live" class="chat-row row-agent">
          <span class="chat-avatar" data-role="assistant" aria-hidden="true"><PhSparkle :size="20" weight="duotone" /></span>
          <article class="chat-message chat-agent chat-live">
            <small>千姬客服</small>
            <ChatTaskPlan v-if="live.planning?.plan_steps?.length" :steps="live.planning.plan_steps" live />
            <details v-else class="agent-trace live-trace" open>
              <summary>Agent 调用过程 <small>{{ liveSummary }}</small></summary>
              <div class="agent-trace-body">
                <div v-if="live.intents.length" class="trace-row"><span>识别意图</span><div class="trace-chips">
                  <span v-for="intent in live.intents" :key="intent" class="trace-chip">{{ intentLabels[intent] ?? intent }}</span>
                </div></div>
                <div v-if="liveNodes.length" class="trace-row"><span>工具调用</span><div class="trace-nodes">
                  <div v-for="node in liveNodes" :key="node.node" class="trace-node">
                    <span>{{ node.label }}</span>
                    <span class="status" :data-state="node.state === 'done' ? traceState(node.status) : node.state">{{ node.state === 'done' ? traceStatus(node.status) : node.state === 'running' ? '调用中' : '等待' }}</span>
                    <small v-if="node.state === 'done'">{{ formatMs(node.elapsed_ms) }}</small>
                  </div>
                </div></div>
              </div>
            </details>
            <p v-if="live.text" class="document-text streaming-text">{{ live.text }}<span class="stream-caret" aria-hidden="true"></span></p>
            <p v-else-if="live.nodes.some(node => node.preview)" class="document-text">{{ live.nodes.find(node => node.preview)?.preview }}</p>
            <p v-else class="muted" role="status">正在组织回复…</p>
          </article>
        </div>
        <p v-if="working && !live" class="chat-working" role="status">正在查询…</p>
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
          <p v-if="selectedTicket.item_name" class="muted">{{ selectedTicket.item_name }} · {{ selectedTicket.item_sku }}</p>
          <ReturnPanel v-if="selectedTicket.return_case" :key="selectedTicket.return_case.id" :record="selectedTicket.return_case" :ticket-no="selectedTicket.ticket_no" customer @changed="refreshReturnCase" />
          <p v-if="selectedTicket.waiting_reason" class="notice">{{ selectedTicket.waiting_reason }}</p>
          <details v-if="selectedTicket.conversation_id !== conversationId && selectedTicket.messages?.length" class="ticket-log">
            <summary>工单沟通记录</summary>
            <article v-for="entry in selectedTicket.messages" :key="entry.id">
              <small v-if="entry.role !== 'customer'">{{ { customer: '你', assistant: '千姬客服', staff: '人工客服' }[entry.role] }} · {{ dateTime(entry.created_at) }}</small>
              <p class="document-text">{{ entry.text }}</p>
              <img v-if="entry.attachment_id" class="chat-photo" :src="`/api/v1/conversations/${selectedTicket.conversation_id}/attachments/${entry.attachment_id}`" alt="工单图片凭证" loading="lazy" />
            </article>
          </details>
          <template v-if="selectedTicket.status === 'resolved'">
            <p class="document-text">{{ selectedTicket.resolution }}</p>
            <div><button class="button-secondary" :disabled="sendingTicket" @click="reopenTicket">重新打开工单</button></div>
          </template>
          <form v-else class="editor-form" @submit.prevent="sendTicketReply">
            <label>补充工单信息<textarea v-model="ticketText" maxlength="2000" rows="2" :disabled="sendingTicket" /></label>
            <div class="actions">
              <label class="button-secondary evidence-picker">添加图片凭证<input type="file" class="sr-only" accept="image/jpeg,image/png,image/webp" :disabled="sendingTicket" @change="pickTicketPhoto" /></label>
              <button v-if="ticketPhoto" type="button" class="button-text" :disabled="sendingTicket" @click="ticketPhoto = null">移除 {{ ticketPhoto.name }}</button>
              <button class="button-secondary" :disabled="sendingTicket || (!ticketText.trim() && !ticketPhoto)">提交补充</button>
            </div>
          </form>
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
