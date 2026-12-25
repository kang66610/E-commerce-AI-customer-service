<script setup lang="ts">
import LoadingShape from '../components/LoadingShape.vue'
import { PhImage, PhPaperPlaneTilt, PhHeadset, PhChatCircleDots, PhSparkle, PhPackage, PhTruck, PhTag, PhArrowCounterClockwise, PhCopy, PhCheck, PhQuotes, PhArrowClockwise, PhThumbsUp, PhThumbsDown } from '@phosphor-icons/vue'
import { vGlassTrack } from '../glass/track'
import GlassLens from '../components/GlassLens.vue'
import TaskProgress from '../components/TaskProgress.vue'
import CompareTray from '../components/CompareTray.vue'
import ChatPhoto from '../components/ChatPhoto.vue'
import ChatOrders from '../components/ChatOrders.vue'
import ProgressRail from '../components/ProgressRail.vue'
import ProductArt from '../components/ProductArt.vue'
import type { StoreProduct } from '../store'
import ReturnPanel from '../components/ReturnPanel.vue'
import { computed, nextTick, onMounted, onUnmounted, ref, shallowRef, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { api, ApiError } from '../api'
import type { ProductBlock, AgentTrace, ChatMessage, Conversation, ConversationDetail, ConversationPage, LiveTrace, MessagePage, PlanningTrace, QueuedMessage, StreamNode, StreamPlan, Turn } from '../chat'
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
const welcomeCards = [
  { icon: PhSparkle, title: '挑款推荐', hint: '按预算和用途找商品', prompt: prompts[0], action: 'prompt' as const },
  { icon: PhTruck, title: '查订单物流', hint: '选择订单看最新轨迹', prompt: prompts[1], action: 'tracking' as const },
  { icon: PhTag, title: '近期优惠', hint: '满减活动与使用规则', prompt: prompts[2], action: 'prompt' as const },
  { icon: PhArrowCounterClockwise, title: '退换货政策', hint: '签收时间与办理流程', prompt: '七天无理由从哪天开始算？', action: 'prompt' as const },
]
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
const REVEAL_INTERVAL_MS = 30
const REVEAL_DRAIN_TICKS = 20
const live = shallowRef<LiveTrace | null>(null)
const avatarLetter = computed(() => user.value?.display_name?.trim().charAt(0) || '你')

const title = computed(() => conversations.value.find(entry => entry.conversation_id === conversationId.value)?.title ?? '新对话')
const handingOff = ref(false)
const working = computed(() => Boolean(activeTurn.value) || sending.value || handingOff.value)
const canSend = computed(() => !contextLoading.value && draft.value.length <= limit.value && !working.value && !outbox.value && !loadingConversation.value && !conversationError.value && Boolean(draft.value.trim() || imageFile.value))
const historyOpen = ref(false)
const historyDrawer = ref<HTMLElement>()
const narrowScreen = matchMedia('(max-width: 640px)')
const mobileHistory = ref(narrowScreen.matches)
let revealFrame = 0
function keepComposerVisible() {
  cancelAnimationFrame(revealFrame)
  revealFrame = requestAnimationFrame(() => {
    if (!narrowScreen.matches || !composer.value || document.activeElement !== composer.value) return
    const viewport = window.visualViewport
    const bottom = viewport ? viewport.offsetTop + viewport.height : window.innerHeight
    const form = composer.value.closest('form')
    if (!form) return
    const bounds = form.getBoundingClientRect()
    if (bounds.bottom > bottom - 6) {
      window.scrollBy({top:Math.min(bounds.bottom - bottom + 6, composer.value.getBoundingClientRect().top - (viewport?.offsetTop ?? 0) - 6), behavior:'instant'})
    }
  })
}
onMounted(() => {
  window.addEventListener('resize',keepComposerVisible)
  window.visualViewport?.addEventListener('resize',keepComposerVisible)
})
onUnmounted(() => {
  window.removeEventListener('resize',keepComposerVisible)
  window.visualViewport?.removeEventListener('resize',keepComposerVisible)
  cancelAnimationFrame(revealFrame)
})
function resizeHistory() {
  historyOpen.value = false
  mobileHistory.value = narrowScreen.matches
}
onMounted(() => narrowScreen.addEventListener('change',resizeHistory))
onUnmounted(() => narrowScreen.removeEventListener('change',resizeHistory))
watch(historyOpen, open => {
  const drawer = historyDrawer.value
  if (!(drawer instanceof HTMLDialogElement)) return
  if (open) drawer.showModal()
  else drawer.close()
}, {flush:'post'})
const following = ref(true)
const picker = ref('')
const context = shallowRef<Pick<StoreProduct, 'sku' | 'name' | 'price_cents' | 'category'> | null>(null)
const contextLoading = ref(false)
const copied = ref('')
const dragging = ref(false)
const prefix = computed(() => context.value ? '咨询商品 ' + context.value.sku + ' · ' + context.value.name + '：' : '')
const limit = computed(() => 2000 - prefix.value.length)
const locked = computed(() => sending.value || Boolean(outbox.value) || contextLoading.value)
const repeatQuestion = computed(() => {
  const answer = messages.value.at(-1)
  const question = messages.value.at(-2)
  const trace = answer?.payload.trace
  if (answer?.role !== 'assistant' || question?.role !== 'customer' || !question.text || question.attachment_id ||
      answer.payload.confirmation || trace?.action || !trace?.intents?.length ||
      answer.payload.blocks?.some(b => b.type === 'action' || b.type === 'ticket')) return ''
  return trace.intents.every(i => ['product','order_tracking','order_payment','return_policy','faq'].includes(i)) ? question.text : ''
})

function followLatest(force = false) {
  if (force) following.value = true
  const el = timeline.value
  if (el && following.value) el.scrollTop = el.scrollHeight
}
function readPosition() {
  const el = timeline.value
  if (el) following.value = el.scrollHeight - el.scrollTop - el.clientHeight < 36
}
function insertText(text: string) {
  if (locked.value) return
  const value = [draft.value, text].filter(Boolean).join('\n')
  if (value.length > limit.value) { actionError.value = '字数超限，请精简后再试。'; return }
  picker.value = ''
  draft.value = value
  void nextTick(() => composer.value?.focus())
}
async function copyMessage(message: ChatMessage) {
  try {
    await navigator.clipboard.writeText(message.text)
    copied.value = message.id
    window.setTimeout(() => { if (copied.value === message.id) copied.value = '' }, 1800)
  } catch { actionError.value = '无法访问剪贴板，请选中文字手动复制。' }
}
watch(picker, async value => {
  if (!value) {
    await nextTick()
    followLatest()
  }
})
function chooseOrder(text: string) {
  if (locked.value) return
  context.value = null
  insertText(text)
}
function receiveImage(event: ClipboardEvent | DragEvent) {
  dragging.value = false
  const data = 'clipboardData' in event ? event.clipboardData : event.dataTransfer
  if (!data?.files.length) return
  event.preventDefault()
  if (locked.value || working.value) return
  if (data.files.length > 1) { actionError.value = '请一次添加一张图片。'; return }
  acceptImage(data.files[0])
}
watch(draft, () => {
  const box = composer.value
  if (!box) return
  box.style.height = 'auto'
  box.style.height = box.scrollHeight + 2 + 'px'
  keepComposerVisible()
}, { flush: 'post' })

const compared = ref<ProductBlock[]>([])
function chosen(product: ProductBlock) {
  return compared.value.some(item => item.sku === product.sku)
}
function toggleCompare(product: ProductBlock) {
  if (chosen(product)) compared.value = compared.value.filter(item => item.sku !== product.sku)
  else if (compared.value.length < 3) compared.value.push(product)
}
function consult(product: ProductBlock) {
  context.value = product
  picker.value = ''
  void nextTick(() => composer.value?.focus())
}
const followUps = computed(() => {
  const last = messages.value.at(-1)
  if (!last || last.role !== 'assistant' || last.payload.confirmation || working.value || context.value) return []
  const options = new Set<string>()
  for (const b of last.payload.blocks ?? []) {
    if (b.type === 'tracking') {
      options.add(b.order_no + ' 这单能退吗？')
      options.add(b.order_no + ' 实付多少钱？')
    } else if (b.type === 'product') {
      options.add('推荐同类的' + b.category)
      options.add(b.sku + ' 还有库存吗？')
    } else if (b.type === 'ticket' || (b.type === 'action' && b.ticket_no)) {
      options.add('查询工单 ' + b.ticket_no + ' 的进度')
    }
  }
  if (last.payload.citations?.length) options.add('退货运费由谁承担？')
  return [...options].slice(0,3)
})
function products(message: ChatMessage) {
  return (message.payload.blocks ?? []).filter((block): block is ProductBlock => block.type === 'product')
}
function moveProducts(event: MouseEvent, direction: number) {
  const track = (event.currentTarget as HTMLElement).closest('.product-controls')?.nextElementSibling
  if (!track) return
  track.scrollBy({ left: direction * track.clientWidth, behavior: window.matchMedia('(prefers-reduced-motion: reduce)').matches ? 'instant' : 'smooth' })
}
function ticketCase(number: string) {
  return linkedTickets.value.get(number)?.return_case
}

const knownTickets = computed(() => {
  const latest = new Map<string, TicketBlock>()
  for (const message of messages.value) {
    for (const block of message.payload.blocks ?? []) if (block.type === 'ticket') latest.set(block.ticket_no, block)
  }
  return latest
})
const hasTickets = computed(() => messages.value.some(message => (message.payload.blocks ?? []).some(
  block => block.type === 'ticket' || (block.type === 'action' && Boolean(block.ticket_no)))))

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
  followLatest()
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
}

function startReveal() {
  if (revealTimer !== null || !live.value) return
  if (window.matchMedia('(prefers-reduced-motion: reduce)').matches) {
    live.value = { ...live.value, text: live.value.text + revealQueue }
    revealQueue = ''
    return
  }
  revealTimer = window.setInterval(() => {
    if (!live.value) {
      clearReveal()
      return
    }
    if (!revealQueue) {
      clearReveal()
      return
    }
    const step = Math.max(1, Math.ceil(revealQueue.length / REVEAL_DRAIN_TICKS))
    const piece = revealQueue.slice(0, step)
    revealQueue = revealQueue.slice(step)
    live.value = { ...live.value, text: live.value.text + piece }
    void nextTick().then(() => { followLatest() })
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
    void nextTick().then(() => { followLatest() })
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
    patch(value => ({ ...value, nodes: [...value.nodes.filter(n => n.node !== data.node), data] }))
  })
  source.addEventListener('delta', (event) => {
    const data = JSON.parse((event as MessageEvent).data) as { text: string }
    revealQueue += data.text
    startReveal()
  })
  source.addEventListener('done', () => {
    if (generation !== viewGeneration || eventSource !== source) return
    // The worker commits cards and text together. Never delay them for the typewriter.
    if (live.value && revealQueue) live.value = { ...live.value, text: live.value.text + revealQueue }
    clearReveal()
    closeStream()
    void poll()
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
  const extra = value.nodes.filter(n => !value.planned.some(plan => plan.node === n.node))
  return [...value.planned, ...extra].map(plan => {
    const finished = done.get(plan.node)
    if (finished) return { ...finished, state: 'done' }
    return { node: plan.node, label: plan.label, status: '', elapsed_ms: undefined, state: 'waiting' }
  })
})
const liveSummary = computed(() => {
  const value = live.value
  if (!value) return ''
  const router = value.router === 'model' ? '模型识别' : value.router === 'fallback' ? '规则兜底' : '规则识别'
  const total = liveNodes.value.length
  return `${router} · ${value.nodes.length}/${total} 个任务`
})

async function loadConversation() {
  following.value = true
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
      confirmation_id: message.confirmation_id, client_message_id: message.client_message_id, text: message.text, attachment_id: message.attachment_id,
    })
    outbox.value = null
    if (conversationId.value !== message.conversationId) return
    draft.value = ''
    context.value = null
    picker.value = ''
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

const rating = ref('')
async function rate(message: ChatMessage, resolved: boolean) {
  if (!message.turn_id || rating.value) return
  rating.value = message.id
  actionError.value = ''
  try {
    await write(`/conversations/${conversationId.value}/turns/${message.turn_id}/feedback`, 'PUT', { resolved })
    messages.value = messages.value.map(row => row.id === message.id ? { ...row, feedback: resolved } : row)
  } catch (reason) { actionError.value = messageFor(reason) }
  finally { rating.value = '' }
}

async function handoff() {
  if (handingOff.value || loadingConversation.value) return
  handingOff.value = true
  actionError.value = ''
  try {
    let id = conversationId.value
    if (!id) {
      const item = await write<Conversation>('/conversations', 'POST')
      id = item.conversation_id
      conversations.value = [item, ...conversations.value]
      await router.replace({ name: 'customer-chat', params: { conversationId: id } })
      await currentLoad
    }
    await write<Turn>(`/conversations/${id}/handoff`, 'POST', { client_message_id: crypto.randomUUID() })
    if (id !== conversationId.value) return
    outbox.value = null
    await loadConversation()
    void refreshHistory()
  } catch (reason) { actionError.value = messageFor(reason) }
  finally { handingOff.value = false }
}

function confirmAction(expected: string, id: string) {
  if (working.value || outbox.value || imageFile.value || draft.value.trim() || context.value) return
  draft.value = expected
  void submit(undefined, id)
}

async function submit(existingImageId?: string, confirmationId?: string) {
  if (contextLoading.value || draft.value.length > limit.value) return
  const text = prefix.value + draft.value.trim()
  const image = imageFile.value
  if ((!text && !image && !existingImageId && !outbox.value) || working.value || loadingConversation.value) return
  followLatest(true)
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
    const message = { confirmation_id: confirmationId, conversationId: id, client_message_id: crypto.randomUUID(), text, attachment_id: attachmentId }
    outbox.value = message
    await transmit(message)
  } catch (reason) { actionError.value = messageFor(reason) }
  finally { sending.value = false }
}

function retryFailed() {
  const message = messages.value.find(item => item.id === failedTurn.value?.user_message_id)
  if (message) {
    context.value = null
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
  acceptImage(file)
  input.value = ''
}

function acceptImage(file: File) {
  if (file.size > 5 * 1024 * 1024 || (file.type && !['image/jpeg', 'image/png', 'image/webp'].includes(file.type))) {
    actionError.value = '请选择 5 MB 以内的 JPG、PNG 或 WebP 图片。'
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
    await refreshReturnCase()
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
    await refreshReturnCase()
  } catch (reason) {
    if (generation === viewGeneration) {
      ticketError.value = messageFor(reason)
      if (reason instanceof ApiError && reason.status === 409) await fetchTicket(ticket.ticket_no, true)
    }
  } finally { sendingTicket.value = false }
}

function newConversation() {
  compared.value = []
  historyOpen.value = false
  context.value = null
  picker.value = ''
  draft.value = ''
  outbox.value = null
  clearImage()
  void router.push({ name: 'customer-chat', params: { conversationId: '' } }).then(() => composer.value?.focus())
}

async function refreshReturnCase() {
  const generation = viewGeneration
  const id = conversationId.value
  const ticket = selectedTicket.value
  if (ticket && (!id || !hasTickets.value || ticket.conversation_id !== id)) {
    await fetchTicket(ticket.ticket_no, true)
    if (generation !== viewGeneration || !id || ticket.conversation_id !== id) return
  }
  await refreshMessages(id, generation)
  await refreshTickets(id, generation)
}

function prompt(text: string) { draft.value = text; void submit() }
function visibilityChanged() { schedulePoll(0) }
function formatMs(value?: number) { return value === undefined ? '—' : value >= 1000 ? `${(value / 1000).toFixed(1)}s` : `${value}ms` }
function traceSummary(trace?: AgentTrace) {
  if (!trace) return ''
  const parts = [trace.router === 'model' ? '模型识别' : trace.router === 'fallback' ? '规则兜底' : '规则识别']
  if (trace.supervisor) parts.push(`${trace.supervisor.rounds} 轮调度`)
  if (trace.nodes?.length) parts.push(`${trace.nodes.length} 个任务`)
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
  historyOpen.value = false
  if (previous || (!sending.value && _id)) {
    compared.value = []
    context.value = null
    picker.value = ''
    draft.value = ''
    outbox.value = null
    clearImage()
  }
  currentLoad = loadConversation()
}, { immediate: true, flush: 'sync' })
watch(() => route.query.pick, mode => {
  picker.value = mode === 'tracking' || mode === 'return' ? mode : ''
}, { immediate: true })
watch(() => route.query.ticket, number => {
  if (conversationId.value && typeof number === 'string' && /^[a-z0-9-]+$/i.test(number)) void fetchTicket(number)
}, { immediate: true })
watch(() => route.query.sku, async (sku, _, cleanup) => {
  if (typeof sku !== 'string' || !sku) { if (!sending.value) context.value = null; return }
  let current = true
  cleanup(() => { current = false; contextLoading.value = false })
  contextLoading.value = true
  try {
    const result = await api<{ product: StoreProduct }>('/store/products/' + encodeURIComponent(sku))
    if (current) context.value = result.product
  } catch { if (current) actionError.value = '无法加载商品，请返回商城重新选择。' }
  finally { if (current) contextLoading.value = false }
}, { immediate: true })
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
    <div class="actions">
      <button class="button-secondary history-toggle" aria-controls="chat-history" :aria-expanded="historyOpen" @click="historyOpen = !historyOpen">{{ historyOpen ? '收起历史' : '历史会话' }}</button>
      <button :disabled="sending" @click="newConversation">＋ 新对话</button>
    </div>
  </header>
  <div class="chat-layout" :aria-busy="loadingHistory || loadingConversation">
    <component :is="mobileHistory ? 'dialog' : 'section'" ref="historyDrawer" @cancel.prevent="historyOpen = false" @click.self="historyOpen = false" id="chat-history" class="panel chat-history" :class="{ expanded: historyOpen }" aria-label="历史会话">
      <div class="panel-heading"><h2>历史会话</h2><button v-if="mobileHistory" class="button-text" @click="historyOpen = false">关闭历史</button></div>
      <p v-if="historyError" class="error panel-body" role="alert">{{ historyError }} <button class="button-text" @click="refreshHistory()">重试</button></p>
      <LoadingShape v-else-if="loadingHistory && !conversations.length" label="正在加载历史会话…" />
      <p v-else-if="!conversations.length" class="panel-body muted">还没有历史会话。</p>
      <div v-else v-glass-track class="chat-history-links glass-track">
        <RouterLink v-for="item in conversations" :key="item.conversation_id" :to="{ name: 'customer-chat', params: { conversationId: item.conversation_id } }"
          :class="{ selected: item.conversation_id === conversationId }" @click="historyOpen = false; context = null; draft = ''; outbox = null; clearImage()">
          <strong>{{ item.title }}</strong><small>{{ dateTime(item.last_message_at ?? item.created_at) }}</small>
        </RouterLink>
      </div>
      <div v-if="historyCursor" class="table-footer"><button class="button-text" :disabled="loadingHistory" @click="refreshHistory(historyCursor)">更多会话</button></div>
    </component>
    <section class="panel chat-panel" :class="{ choosing: picker }" aria-label="客服对话">
      <div class="panel-heading chat-panel-head">
        <h2>{{ title }}</h2>
        <button type="button" class="button-text chat-handoff-btn" :disabled="handingOff || loadingConversation || sending" @click="handoff">
          <PhHeadset :size="16" weight="duotone" aria-hidden="true" />转人工
        </button>
      </div>
      <div ref="timeline" class="chat-timeline" @scroll.passive="readPosition" @load.capture="followLatest()" role="log" aria-label="对话消息">
        <p v-if="conversationError" class="error" role="alert">{{ conversationError }} <button class="button-text" @click="loadConversation">重新加载</button></p>
        <LoadingShape v-else-if="loadingConversation" kind="chat" label="正在加载对话…" />
        <div v-else-if="!messages.length" class="chat-welcome">
          <span class="chat-emblem" aria-hidden="true"><PhChatCircleDots :size="30" weight="duotone" /></span>
          <h3>你好，需要查什么？</h3>
          <p class="muted welcome-sub">一句话查询商品、物流与政策，也可以直接拖入或粘贴商品图片。</p>
          <div v-if="context" class="chat-prompts"><button v-for="question in ['这款还有库存吗？','这款多少钱？','有什么优惠？']" :key="question" class="button-secondary" :disabled="locked || working || !!draft" @click="insertText(question)">{{ question }}</button></div>
          <div v-else class="welcome-grid">
            <button v-for="card in welcomeCards" :key="card.title" type="button" class="welcome-card"
              :disabled="working || locked || !!draft"
              @click="card.action === 'tracking' ? picker = 'tracking' : prompt(card.prompt)">
              <span class="welcome-card-icon" aria-hidden="true"><component :is="card.icon" :size="19" weight="duotone" /></span>
              <span><strong>{{ card.title }}</strong><small>{{ card.hint }}</small></span>
            </button>
          </div>
        </div>
        <div v-for="message in messages" :key="message.id" class="chat-row" :class="[message.role === 'customer' ? 'row-customer' : 'row-agent', { 'chat-fresh': message === messages.at(-1) && !loadingConversation }]">
          <span class="chat-avatar" :data-role="message.role" aria-hidden="true">
            <template v-if="message.role === 'customer'">{{ avatarLetter }}</template>
            <PhHeadset v-else-if="message.role === 'staff'" :size="20" weight="duotone" />
            <PhSparkle v-else :size="20" weight="duotone" />
          </span>
          <article class="chat-message" :class="message.role === 'customer' ? 'chat-customer' : 'chat-agent'">
          <small v-if="message.role !== 'customer'">{{ { customer: '你', assistant: '千姬客服', staff: '人工客服' }[message.role] }}</small>
          <TaskProgress v-if="message.payload.trace?.nodes?.length && !message.payload.trace.planning?.plan_steps?.length" :nodes="message.payload.trace.nodes" />
          <ChatTaskPlan v-if="message.payload.trace?.planning?.plan_steps?.length"
            :steps="message.payload.trace.planning.plan_steps" :historical="messages.at(-1)?.id !== message.id || working" />
          <ChatPhoto v-if="message.attachment_id" :src="`/api/v1/conversations/${conversationId}/attachments/${message.attachment_id}`" alt="已发送的商品图片" />
          <p v-if="message.text" class="document-text">{{ message.text }}</p>
          <div v-if="message.payload.confirmation && messages.at(-1)?.id === message.id" class="chat-block">
            <strong>{{ actionLabels[message.payload.confirmation.action] }} · {{ message.payload.confirmation.order_no }}</strong>
            <small>确认有效至 {{ dateTime(message.payload.confirmation.expires_at) }}</small>
            <div class="actions">
              <button type="button" class="button-secondary" :disabled="working || Boolean(outbox || imageFile || draft.trim() || context)"
                @click="confirmAction(message.payload.confirmation.expected, message.payload.confirmation.prompt_turn_id)">{{ message.payload.confirmation.expected }}</button>
              <button type="button" class="button-text" :disabled="working || Boolean(outbox || imageFile || draft.trim() || context)" @click="prompt('暂不操作')">暂不操作</button>
            </div>
          </div>
          <div v-if="message.payload.blocks?.length" class="chat-blocks">
            <div v-if="products(message).length > 1" class="product-controls split-line">
              <small>推荐商品 · {{ products(message).length }} 款</small>
              <div class="actions">
                <button class="button-text" aria-label="上一款商品" @click="moveProducts($event, -1)">←</button>
                <button class="button-text" aria-label="下一款商品" @click="moveProducts($event, 1)">→</button>
              </div>
            </div>
            <div v-if="products(message).length" class="product-track" aria-label="推荐商品">
              <div v-for="block in products(message)" :key="block.sku" class="chat-block">
                <RouterLink class="context-product" :to="{ name: 'store-product', params: { sku: block.sku } }">
                  <ProductArt :sku="block.sku" :category="block.category" />
                  <div><strong>{{ block.name }}</strong><small>{{ block.category }} · {{ block.sku }} · {{ block.in_stock ? '有库存' : '缺货' }}</small></div>
                  <strong class="numeric">{{ money(block.price_cents) }}</strong>
                </RouterLink>
                <div class="actions">
                  <RouterLink class="button-text link-button" :to="{ name: 'store-product', params: { sku: block.sku } }">查看商品</RouterLink>
                  <button class="button-secondary" :disabled="locked || working" @click="consult(block)">咨询这款</button>
                  <button class="button-text" :aria-pressed="chosen(block)" :disabled="!chosen(block) && compared.length >= 3" @click="toggleCompare(block)">{{ chosen(block) ? '取消对比' : '加入对比' }}</button>
                  <button class="button-text" :disabled="locked || working || !!draft" @click="context = null; insertText('推荐' + Math.max(0, Math.ceil(block.price_cents / 100) - 1) + '元以内的' + block.category)">便宜一点</button>
                </div>
              </div>
            </div>
            <div v-for="block in message.payload.blocks.filter(b => b.type !== 'product')" :key="block.type === 'tracking' ? block.order_no : block.type === 'action' ? `${block.action}:${block.order_no}` : block.ticket_no" class="chat-block">
              <template v-if="block.type === 'tracking'"><div class="split-line"><strong class="mono">{{ block.order_no }}</strong><span class="status" :data-state="block.status">{{ labels[block.status] }}</span></div>
                <ProgressRail :status="block.status" />
                <small>{{ block.carrier }} · <span class="mono">{{ block.tracking_no }}</span></small>
                <div v-if="block.last_location">最新节点 {{ block.last_location }}</div><div v-if="block.eta_at">预计送达 {{ dateTime(block.eta_at) }}</div>
                <small>轨迹更新于 {{ dateTime(block.last_event_at ?? block.synced_at) }}<template v-if="shipmentSources[block.source]"> · {{ shipmentSources[block.source] }}</template><template v-if="block.provider_mode === 'test'"> · 物流信息待核实</template></small>
                <small v-if="block.stale">轨迹超过 24 小时未同步</small>
                <div class="actions">
                  <RouterLink class="button-secondary link-button" :to="{ path: '/customer', query: { order: block.order_no } }">查看完整轨迹</RouterLink>
                  <button class="button-text" :disabled="locked" @click="insertText(block.order_no + ' 的物流，')">咨询物流</button>
                </div>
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
                <template v-if="ticketCase(block.ticket_no)">
                  <ProgressRail :status="ticketCase(block.ticket_no)!.status" :kind="ticketCase(block.ticket_no)!.service_kind" />
                  <strong>{{ ticketCase(block.ticket_no)?.label }}</strong>
                </template>
                <div class="split-line"><small class="mono">{{ block.ticket_no }}</small><button class="button-text" :aria-label="`查看工单 ${block.ticket_no}`" @click="fetchTicket(block.ticket_no)">工单详情</button></div>
              </template>
            </div>
          </div>
          <ul v-if="message.payload.citations?.length" class="chat-citations" aria-label="政策来源">
            <li v-for="citation in message.payload.citations" :key="citation.version_id ?? `${citation.article_key}:${citation.version_no}`">{{ citation.title }} · v{{ citation.version_no }}<span v-if="citation.category"> · {{ citation.category }}</span><span v-if="citation.effective_from"> · 生效于 {{ dateTime(citation.effective_from) }}</span></li>
          </ul>
          <div v-if="message.text || (message.role === 'assistant' && message.turn_id)" class="message-meta-bar">
            <div v-if="message.text" class="actions message-tools">
              <button type="button" class="button-text" @click="copyMessage(message)">
                <component :is="copied === message.id ? PhCheck : PhCopy" :size="14" aria-hidden="true" />{{ copied === message.id ? '已复制' : '复制' }}
              </button>
              <button type="button" class="button-text" :disabled="locked" @click="insertText('关于「' + message.text.slice(0, 160) + (message.text.length > 160 ? '…' : '') + '」，我想问：')">
                <PhQuotes :size="14" aria-hidden="true" />引用追问
              </button>
              <button v-if="message === messages.at(-1) && repeatQuestion" type="button" class="button-text" :disabled="working || locked || !!(draft || imageFile || context)" @click="prompt(repeatQuestion)">
                <PhArrowClockwise :size="14" aria-hidden="true" />重新生成
              </button>
            </div>
            <div v-if="message.role === 'assistant' && message.turn_id" class="actions message-feedback" aria-label="回答反馈">
              <button v-for="choice in [true, false]" :key="String(choice)" type="button" class="button-text feedback-btn"
                :class="{ 'feedback-active': message.feedback === choice }"
                :aria-pressed="message.feedback === choice" :disabled="Boolean(rating) || message.feedback === choice"
                @click="rate(message, choice)">
                <component :is="choice ? PhThumbsUp : PhThumbsDown" :size="14" :weight="message.feedback === choice ? 'fill' : 'regular'" aria-hidden="true" />
                {{ message.feedback === choice ? '✓ ' : '' }}{{ choice ? '已解决' : '未解决' }}
              </button>
            </div>
          </div>
          <div v-if="message.role === 'assistant' && message.feedback === false" class="actions feedback-followup">
            <button class="button-secondary" :disabled="locked" @click="insertText('我的问题还没有解决，补充说明：')">补充问题</button>
            <button v-if="message === messages.at(-1)" class="button-secondary" :disabled="working || locked" @click="handoff">请人工跟进</button>
          </div>
          <details v-if="message.role === 'assistant' && message.payload.trace" class="agent-trace">
            <summary><span>Agent 处理轨迹</span><small class="trace-badge">{{ traceSummary(message.payload.trace) }}</small></summary>
            <div class="agent-trace-body">
              <div class="trace-row"><span>识别意图</span><div class="trace-chips">
                <span v-for="intent in message.payload.trace?.intents ?? []" :key="intent" class="trace-chip">{{ intentLabels[intent] ?? intent }}</span>
              </div></div>
              <div class="trace-row"><span>路由</span><div>{{ message.payload.trace?.planning ? '动态规划' : message.payload.trace?.router === 'model' ? '模型识别' : message.payload.trace?.router === 'fallback' ? '规则兜底' : '规则识别' }} · {{ formatMs(message.payload.trace?.router_ms) }}</div></div>
              <div v-if="message.payload.trace?.retrieval" class="trace-row"><span>知识检索</span><div>{{ retrievalMode(message.payload.trace.retrieval.mode) }} · {{ message.payload.trace.retrieval.hit ? '命中证据' : '未命中' }} · {{ retrievalTiming(message.payload.trace.retrieval) }}<small v-if="message.payload.trace.retrieval.rewritten_query">改写：{{ message.payload.trace.retrieval.rewritten_query }}</small></div></div>
              <div v-if="message.payload.trace?.planning?.executed?.length && !message.payload.trace.planning.plan_steps?.length" class="trace-row"><span>规划步骤</span><div class="trace-chips">
                <span v-for="step in message.payload.trace.planning.executed" :key="step" class="trace-chip">{{ planningLabels[step] ?? step }}</span>
              </div></div>
              <div v-if="message.payload.trace?.nodes?.length" class="trace-row"><span>任务执行</span><div class="trace-nodes">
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
            <TaskProgress v-else-if="liveNodes.length" :nodes="liveNodes" live />
            <p v-else-if="!live.text" class="muted" role="status">正在识别问题并安排查询…</p>
            <details v-if="!live.planning?.plan_steps?.length" class="agent-trace live-trace">
              <summary>Agent 调用过程 <small>{{ liveSummary }}</small></summary>
              <div class="agent-trace-body">
                <div v-if="live.intents.length" class="trace-row"><span>识别意图</span><div class="trace-chips">
                  <span v-for="intent in live.intents" :key="intent" class="trace-chip">{{ intentLabels[intent] ?? intent }}</span>
                </div></div>
                <div v-if="liveNodes.length" class="trace-row"><span>任务执行</span><div class="trace-nodes">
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
            <p v-else-if="live.planning || liveNodes.length" class="muted" role="status">正在组织回复…</p>
          </article>
        </div>
        <div v-if="followUps.length" class="chat-prompts" aria-label="接着问">
          <button v-for="text in followUps" :key="text" class="button-secondary" :disabled="locked" @click="insertText(text)">{{ text }}</button>
        </div>
        <p v-if="working && !live" class="chat-working" role="status">正在查询…</p>
        <p v-if="pollError" class="error" role="alert">{{ pollError }} 正在尝试重新连接。</p>
        <p v-if="failedTurn" class="error" role="alert">这条消息处理失败。 <button class="button-text" :disabled="working" @click="retryFailed">重新发送</button></p>
      </div>
      <section v-if="ticketNumber" class="panel-body chat-ticket-detail" aria-label="顾客工单详情">
        <div class="split-line"><h3 class="mono">{{ ticketNumber }}</h3><button :disabled="sendingTicket" class="button-text" @click="closeTicket">关闭工单详情</button></div>
        <LoadingShape v-if="ticketLoading" kind="chat" label="正在加载工单…" />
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
              <ChatPhoto v-if="entry.attachment_id" :src="`/api/v1/conversations/${selectedTicket.conversation_id}/attachments/${entry.attachment_id}`" alt="工单图片凭证" />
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
      <ChatOrders v-if="picker" :initial="picker" @close="picker = ''" @choose="chooseOrder" @ticket="number => { picker = ''; fetchTicket(number) }" />
      <form class="chat-composer" :class="{ dragging }" @dragover.prevent="dragging = true" @dragleave.self="dragging = false" @drop.prevent="receiveImage" @paste="receiveImage" @submit.prevent="submit()">
        <button v-if="!following" class="button-secondary jump" type="button" @click="followLatest(true)">↓ 回到最新消息</button>
        <CompareTray v-if="compared.length" :items="compared" :locked="locked || working" @ask="consult" @remove="toggleCompare" @clear="compared = []" />
        <small v-if="contextLoading">正在获取商品…</small>
        <div v-if="context" class="context-product">
          <ProductArt :sku="context.sku" :category="context.category" />
          <div><strong>{{ context.name }}</strong><small>{{ context.sku }} · {{ money(context.price_cents) }}</small></div>
          <button type="button" class="button-text" :disabled="locked" @click="context = null">移除商品</button>
        </div>
        <p v-if="actionError" class="error" role="alert">{{ actionError }} <button v-if="outbox && !activeTurn" type="button" class="button-text" :disabled="sending" @click="submit()">重试提交</button><button v-else-if="conversationId && !activeTurn && !imageFile" type="button" class="button-text" @click="loadConversation">重新加载</button></p>
        <div v-if="imagePreview" class="chat-image-draft"><ChatPhoto :src="imagePreview" alt="待发送的商品图片" /><button type="button" class="button-text" :disabled="sending || Boolean(outbox)" @click="clearImage">移除图片</button></div>
        <input ref="imageInput" type="file" class="chat-image-input" accept="image/jpeg,image/png,image/webp" aria-label="选择商品图片" tabindex="-1" @change="pickImage" />
        <label for="chat-message" class="sr-only">客服消息</label>
        <textarea id="chat-message" @focus="keepComposerVisible" ref="composer" v-model="draft" rows="2" :maxlength="limit" placeholder="输入问题，或粘贴、拖入商品图片" :readonly="sending || Boolean(outbox)" @keydown.ctrl.enter.prevent="!$event.isComposing && canSend && submit()" @keydown.meta.enter.prevent="!$event.isComposing && canSend && submit()" />
        <div class="composer-bar split-line">
          <div class="actions composer-tools">
            <button type="button" class="button-text composer-tool" :disabled="working || locked" @click="picker = picker ? '' : 'tracking'">
              <PhPackage :size="17" aria-hidden="true" />订单
            </button>
            <button type="button" class="button-text composer-tool" :disabled="working || loadingConversation || Boolean(outbox)" @click="imageInput?.click()">
              <PhImage :size="17" aria-hidden="true" />添加图片
            </button>
            <small class="key-hint">Ctrl / ⌘ + Enter 发送</small>
          </div>
          <div class="actions composer-send-group">
            <small class="char-count">{{ draft.length }} / {{ limit }}</small>
            <button class="lens-host send-button" :disabled="!canSend">
              <GlassLens />发送<PhPaperPlaneTilt :size="17" weight="fill" aria-hidden="true" />
            </button>
          </div>
        </div>
      </form>
    </section>
  </div>
</template>

<style scoped>
.history-toggle { display:none }
.chat-panel { min-width:0; align-content:stretch }
.chat-panel-head { gap:.65rem }
.chat-panel-head h2 { min-width:0; overflow:hidden; text-overflow:ellipsis; white-space:nowrap }
.chat-handoff-btn { flex:none; min-height:2rem; padding:.25rem .68rem; font-size:.8rem; color:var(--muted); border:1px solid var(--line); background:var(--surface-strong) }
.chat-handoff-btn:hover { color:var(--brand); border-color:var(--tint-border); background:var(--tint-soft) }
.chat-timeline .chat-row { flex-shrink:0; min-width:0 }
.chat-row:has(.chat-block) { width:100% }
.chat-message, .chat-blocks, .chat-block, .chat-composer { grid-template-columns:minmax(0,1fr); min-width:0 }
.chat-composer textarea { resize:none; overflow-y:auto }
.chat-composer.dragging { outline:2px dashed var(--focus-ring); outline-offset:-6px; background:var(--tint-soft) }
.chat-composer.dragging::after {
  content:'松开即可添加商品图片';
  position:absolute; inset:6px; z-index:4;
  display:grid; place-items:center;
  border-radius:.95rem;
  background:var(--surface-overlay);
  backdrop-filter:blur(8px);
  color:var(--brand-deep);
  font-weight:650;
  font-size:.92rem;
  pointer-events:none;
}
.chat-composer.dragging > * { pointer-events:none }
.chat-composer .jump { position:absolute; top:-2.9rem; left:50%; translate:-50%; background:var(--surface-float); box-shadow:var(--shadow-md) }
.composer-bar { gap:.5rem; align-items:center }
.composer-tools { gap:.25rem; align-items:center }
.composer-tool { min-height:2rem; padding:.25rem .62rem; font-size:.8rem; color:var(--muted) }
.composer-tool:hover { color:var(--brand) }
.composer-tools .key-hint { margin-left:.35rem; color:var(--muted-soft); font-size:.73rem }
.composer-send-group { gap:.65rem; align-items:center }
.char-count { font-size:.74rem; color:var(--muted-soft); font-variant-numeric:tabular-nums }

/* Welcome 2x2 scenario cards */
.welcome-sub { font-size:.86rem; max-width:26rem; margin-top:-.35rem }
.welcome-grid { display:grid; grid-template-columns:repeat(2, minmax(0, 1fr)); gap:.65rem; width:min(100%, 34rem); margin-top:.35rem; text-align:left }
.welcome-card {
  display:flex; align-items:center; justify-content:flex-start; gap:.7rem;
  min-height:0; padding:.8rem .9rem;
  border:1px solid var(--line); border-radius:1rem;
  background:var(--surface-card); color:var(--ink);
  box-shadow:var(--shadow-xs); white-space:normal; text-align:left; font-weight:500;
  transition:border-color .16s var(--ease), background-color .16s var(--ease), translate .16s var(--ease), box-shadow .16s var(--ease);
}
.welcome-card:hover:not(:disabled) {
  background:var(--surface-input-focus); border-color:var(--tint-border);
  box-shadow:var(--shadow-sm); translate:0 -1px;
}
.welcome-card-icon {
  display:grid; place-items:center; flex:none;
  width:2.2rem; height:2.2rem; border-radius:.7rem;
  background:var(--tint); color:var(--brand);
}
.welcome-card strong { display:block; font-size:.86rem; color:var(--ink-strong); font-weight:620 }
.welcome-card small { display:block; font-size:.73rem; color:var(--muted); margin-top:.08rem }

/* Compact, quiet message actions */
.message-meta-bar { display:flex; flex-wrap:wrap; align-items:center; justify-content:space-between; gap:.3rem .65rem; margin-top:.15rem }
.message-tools { gap:.15rem; flex-wrap:wrap }
.message-feedback { gap:.15rem; margin-left:auto }
.message-tools button, .feedback-btn {
  font-size:.74rem; min-height:1.7rem; padding:.15rem .45rem;
  color:var(--muted-soft); gap:.26rem; font-weight:540;
}
.message-tools button:hover, .feedback-btn:hover { color:var(--brand) }
.feedback-btn.feedback-active { color:var(--brand-deep); background:var(--tint); border-color:var(--tint-border); opacity:1 }
.feedback-followup { gap:.45rem; margin-top:.15rem }
.feedback-followup .button-secondary { min-height:1.95rem; padding:.2rem .72rem; font-size:.78rem }
.trace-badge {
  display:inline-flex; align-items:center;
  padding:.08rem .5rem; border-radius:99rem;
  background:var(--surface-muted); color:var(--muted);
  font-size:.66rem; font-variant-numeric:tabular-nums;
}
@media (hover:hover) and (pointer:fine) {
  .row-agent .message-meta-bar { opacity:.62; transition:opacity .16s var(--ease) }
  .row-agent:is(:hover, :focus-within) .message-meta-bar,
  .row-agent .message-meta-bar:has(.feedback-active) { opacity:1 }
  .row-customer .message-tools { opacity:.55; transition:opacity .16s var(--ease) }
  .row-customer:is(:hover, :focus-within) .message-tools { opacity:1 }
}

.context-product { display:flex; align-items:center; gap:.7rem; color:inherit; font-size:.87rem; text-decoration:none; min-width:0 }
.context-product > div:nth-child(2) { flex:1; min-width:0; overflow-wrap:anywhere }
.context-product small { display:block; margin-top:.2rem; color:var(--muted) }
.context-product :deep(.product-art) { flex:none; width:3rem; height:3rem; min-height:0; border-radius:.82rem }
.context-product :deep(.product-art-glyph) { font-size:1.6rem; width:100%; height:100% }
.chat-block { background:var(--surface-panel); border-radius:1rem; gap:.6rem }
.product-track { display:grid; grid-auto-flow:column; grid-auto-columns:100%; gap:.5rem; overflow-x:auto; scroll-snap-type:x mandatory; scrollbar-width:thin; scrollbar-color:var(--stroke) transparent }
.product-track .chat-block { scroll-snap-align:start; min-width:0; grid-template-columns:minmax(0,1fr) }
.product-controls button { min-width:2.1rem; font-size:1rem }
.chat-block .actions { gap:.4rem; flex-wrap:wrap }

/* Full-viewport desktop chat layout */
@media (min-width: 68.01rem) {
  :global(.store-shell:has(.chat-panel) .store-main) { padding-bottom: 1.1rem }
  :global(.store-shell:has(.chat-panel) .page-heading) { margin-bottom: .9rem }
  .chat-layout { align-items:stretch }
  .chat-history { position:sticky; top:8.3rem; max-height:calc(100dvh - 10.6rem); display:flex; flex-direction:column }
  .chat-history-links { flex:1; max-height:none }
  .chat-panel { height:calc(100dvh - 10.6rem); min-height:30rem; grid-template-rows:auto minmax(0,1fr) auto }
  .chat-timeline { max-height:none; min-height:0 }
}

@media (max-width: 640px) {
  :global(.store-shell:has(.chat-layout) .store-sticky) { position:static }
  .page-heading { flex-direction:row; align-items:center; gap:.4rem; margin-bottom:.7rem }
  .page-heading h1 { font-size:1.28rem }
  .page-heading p, .chat-history:not(.expanded), .key-hint { display:none }
  .history-toggle { display:inline-flex }
  .page-heading button { font-size:.8rem; padding-inline:.65rem }
  .chat-panel { min-height:0; grid-template-rows:auto auto auto }
  .chat-panel.choosing .chat-timeline { display:none }
  .chat-panel .panel-heading h2 { overflow:hidden; white-space:nowrap; text-overflow:ellipsis; max-width:100% }
  .chat-panel .panel-heading { padding:.65rem .85rem }
  .chat-panel .chat-welcome { padding:.25rem 0; gap:.45rem }
  .chat-welcome .chat-emblem, .welcome-sub { display:none }
  .chat-welcome h3 { font-size:1.1rem }
  .welcome-grid { grid-template-columns:1fr; gap:.4rem; width:100% }
  .welcome-card { padding:.62rem .75rem }
  .welcome-card-icon { width:1.9rem; height:1.9rem }
  .chat-panel .chat-row { max-width:100%; gap:.35rem }
  .chat-row .chat-message { padding:.7rem }
  .chat-panel .chat-timeline { padding:.6rem; min-height:13rem; max-height:clamp(14rem, 100dvh - 33rem, 52dvh) }
  .chat-composer { padding:.75rem }
  .composer-tools { gap:.15rem }
  .composer-tool { font-size:.78rem; padding-inline:.45rem }
  .char-count { font-size:.7rem }
  .context-product { flex-wrap:wrap; gap:.4rem }
  .context-product > div:nth-child(2) { flex-basis:6rem }
  .chat-block { padding:.6rem }
  .message-feedback { margin-left:0 }
}
@media (max-width: 350px) {
  .composer-tool svg { display:none }
  .page-heading .actions { gap:.25rem }
  .page-heading button { padding-inline:.45rem }
}
</style>
