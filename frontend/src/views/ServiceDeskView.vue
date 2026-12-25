<script setup lang="ts">
import LoadingShape from '../components/LoadingShape.vue'
import { onMounted, ref } from 'vue'
import { PhArrowUpRight, PhChatCircleDots, PhHeadset, PhArrowCounterClockwise, PhSparkle, PhTruck } from '@phosphor-icons/vue'
import GlassScene from '../components/GlassScene.vue'
import GlassLens from '../components/GlassLens.vue'
import { api } from '../api'
import ProductCard from '../components/ProductCard.vue'
import type { Conversation } from '../chat'
import { user } from '../session'
import type { StorePage, StoreProduct } from '../store'
import { ticketKinds, ticketStatuses, type Ticket } from '../tickets'
import { dateTime, labels, messageFor, money, type Order, type Page } from '../workspace'

const orders = ref<Order[]>([])
const conversations = ref<Conversation[]>([])
const tickets = ref<Ticket[]>([])
const featured = ref<StoreProduct[]>([])
const loading = ref(true)
const error = ref('')

const shortcuts = [
  { icon: PhTruck, label: '查订单物流', hint: '查看包裹最新进度', pick: 'tracking' },
  { icon: PhArrowCounterClockwise, label: '退货资格', hint: '查询订单适用政策', pick: 'return' },
  { icon: PhSparkle, label: '商品推荐', hint: '按预算和偏好挑选', prompt: '推荐一款 500 元以内的手表' },
  { icon: PhHeadset, label: '转人工', hint: '提交工单，跟进处理', prompt: '转人工' },
]

async function load() {
  loading.value = true
  error.value = ''
  try {
    featured.value = (await api<StorePage>('/store/products?featured=1&limit=4')).items
  } catch (reason) {
    error.value = messageFor(reason)
  }
  if (user.value?.role === 'customer') {
    try {
      const [orderPage, conversationPage, ticketPage] = await Promise.all([
        api<Page<Order>>('/customer/orders'),
        api<Page<Conversation>>('/conversations'),
        api<Page<Ticket>>('/tickets'),
      ])
      orders.value = orderPage.items.slice(0, 3)
      conversations.value = conversationPage.items.slice(0, 3)
      tickets.value = ticketPage.items.filter(ticket => ticket.status !== 'resolved').slice(0, 3)
    } catch (reason) {
      error.value = messageFor(reason)
    }
  }
  loading.value = false
}

onMounted(load)
</script>

<template>
  <p v-if="error" class="error" role="alert">{{ error }} <button class="button-secondary" :disabled="loading" @click="load">重试</button></p>

  <header class="service-hero">
    <GlassScene />
    <div class="service-hero-copy">
      <p class="eyebrow">千姬服务台</p>
      <h1>{{ user ? `${user.display_name}，有什么可以帮你？` : '有什么可以帮你？' }}</h1>
      <p>发张照片找商品，或用一句话查物流、问优惠和售后政策。</p>
      <div class="actions">
        <RouterLink class="link-button service-primary lens-host" to="/customer/chat">
          <GlassLens /><PhChatCircleDots :size="21" weight="duotone" aria-hidden="true" />开始对话
          <span class="action-drop"><PhArrowUpRight :size="16" weight="bold" aria-hidden="true" /></span>
        </RouterLink>
        <RouterLink class="link-button button-secondary service-secondary lens-host" :to="{ path: '/customer/chat', query: { pick: 'tracking' } }"><GlassLens />选择订单查物流</RouterLink>
      </div>
    </div>
  </header>

  <section class="service-shortcuts" aria-label="快捷服务">
    <RouterLink v-for="item in shortcuts" :key="item.label" class="service-shortcut"
      :to="{ path: '/customer/chat', query: { prompt: item.prompt, pick: item.pick } }">
      <span class="service-shortcut-mark" aria-hidden="true"><component :is="item.icon" :size="24" weight="duotone" /></span>
      <div><strong>{{ item.label }}</strong><small>{{ item.hint }}</small></div>
      <PhArrowUpRight class="shortcut-arrow" :size="17" aria-hidden="true" />
    </RouterLink>
  </section>

  <section v-if="!user" class="panel service-guest-banner" aria-label="登录提示">
    <div>
      <strong>登录后同步你的订单、工单与会话记录</strong>
      <p class="muted">也可以先直接逛逛下方商品库，或进入帮助中心查看售后政策。</p>
    </div>
    <div class="actions">
      <RouterLink class="link-button" to="/login">去登录</RouterLink>
      <RouterLink class="button-secondary link-button" to="/customer/help">查看帮助中心</RouterLink>
    </div>
  </section>

  <div v-else class="service-columns">
    <section class="panel" aria-label="最近订单">
      <div class="panel-heading"><h2>最近订单</h2><RouterLink class="button-text link-button" to="/customer">全部订单 →</RouterLink></div>
      <LoadingShape v-if="loading" kind="rows" label="正在加载订单…" />
      <p v-else-if="!orders.length" class="panel-body muted">还没有订单。</p>
      <div v-else class="service-orders">
        <RouterLink v-for="order in orders" :key="order.order_no" class="service-order-row" :to="{ path: '/customer', query: { order: order.order_no } }">
          <div><strong class="mono" :title="order.order_no">{{ order.order_no }}</strong><small>{{ dateTime(order.placed_at) }}</small></div>
          <span class="status" :data-state="order.status">{{ labels[order.status] }}</span>
          <strong class="numeric">{{ order.paid_cents == null ? '合计' : '实付' }} {{ money(order.paid_cents ?? order.total_cents) }}</strong>
        </RouterLink>
      </div>
    </section>

    <section class="panel" aria-label="进行中工单">
      <div class="panel-heading"><h2>进行中工单</h2><small>超过 1 天未结案建议关注</small></div>
      <LoadingShape v-if="loading" kind="rows" label="正在加载工单…" />
      <p v-else-if="!tickets.length" class="panel-body muted">当前没有进行中的工单。</p>
      <div v-else class="service-tickets">
        <RouterLink v-for="ticket in tickets" :key="ticket.ticket_no" class="service-ticket-row"
          :to="ticket.conversation_id ? { name: 'customer-chat', params: { conversationId: ticket.conversation_id }, query: { ticket: ticket.ticket_no } } : '/customer/chat'">
          <div class="split-line"><strong>{{ ticketKinds[ticket.kind] }}</strong><span class="status" :data-state="ticket.status">{{ ticketStatuses[ticket.status] }}</span></div>
          <small class="mono" :title="ticket.ticket_no">{{ ticket.ticket_no }} · {{ dateTime(ticket.updated_at) }}</small>
          <small>{{ ticket.summary }}</small>
        </RouterLink>
      </div>
    </section>
  </div>

  <section v-if="user" class="panel service-conversations" aria-label="最近会话">
    <div class="panel-heading"><h2>最近会话</h2><RouterLink class="button-text link-button" to="/customer/chat">新对话 →</RouterLink></div>
    <LoadingShape v-if="loading" label="正在加载最近会话…" />
    <div v-else-if="!conversations.length" class="panel-body muted">还没有会话，发起第一条咨询吧。</div>
    <div v-else class="service-conversation-list">
      <RouterLink v-for="item in conversations" :key="item.conversation_id"
        :to="{ name: 'customer-chat', params: { conversationId: item.conversation_id } }">
        <strong>{{ item.title }}</strong><small>{{ dateTime(item.last_message_at ?? item.created_at) }}</small>
      </RouterLink>
    </div>
  </section>

  <section class="home-section" :aria-busy="loading">
    <header class="section-heading"><h2>主推数码</h2><RouterLink to="/products">全部商品 →</RouterLink></header>
    <LoadingShape v-if="loading && !featured.length" label="正在加载商品…" kind="catalog" />
    <div v-else class="product-grid">
      <ProductCard v-for="product in featured" :key="product.sku" :product="product" />
    </div>
  </section>
</template>

<style scoped>
.service-guest-banner {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: .85rem 1.25rem;
  margin-top: 1.1rem;
  padding: 1.05rem 1.25rem;
  background: var(--surface-panel);
}
.service-guest-banner strong { display: block; font-size: .95rem; color: var(--ink-strong); }
.service-guest-banner p { margin-top: .2rem; font-size: .82rem; }
</style>
