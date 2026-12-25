<script setup lang="ts">
import LoadingShape from '../components/LoadingShape.vue'
import { computed, onMounted, onUnmounted, reactive, ref, shallowRef } from 'vue'
import { PhActivity, PhArrowClockwise, PhChartLineUp, PhClock, PhDownloadSimple, PhHeadset, PhPackage, PhReceipt, PhWallet } from '@phosphor-icons/vue'
import { api } from '../api'
import AgentInsights, {type TurnRow} from '../components/AgentInsights.vue'
import AnalyticsDistribution from '../components/AnalyticsDistribution.vue'
import AnalyticsTrendLine from '../components/AnalyticsTrendLine.vue'
import { messageFor, money } from '../workspace'

type Count = { key: string; label: string; count: number }
type Ratio = { count: number; total: number; rate: number | null }
type TrendKey = 'order_value_cents' | 'returns' | 'open_tickets' | 'orders' | 'turns' | 'tickets' | 'refund_cents'
type Day = { open_tickets:number; date: string; orders: number; turns: number; tickets: number; returns: number; conversations: number;
  order_value_cents: number; paid_cents: number; refund_cents: number }
type Snapshot = {
  market_demo_orders?: number;
  start: string; end: string; as_of: string; daily: Day[];
  summary: Record<string, number>;
  breakdown: Record<string, Count[]>;
  quality: Record<string, Ratio | number | null>;
  release_gate: { passed: boolean; reviewed_samples: number }
}

const dateFormatter = new Intl.DateTimeFormat('zh-CN', { timeZone: 'Asia/Shanghai', dateStyle: 'medium', timeStyle: 'medium' })
const numberFormatter = new Intl.NumberFormat('zh-CN')
const formatNumber = (number: number) => numberFormatter.format(number)
const formatPercent = (rate: number) => `${(rate * 100).toFixed(1)}%`
const formatTime = (milliseconds: number) => milliseconds < 1000 ? `${milliseconds} ms`
  : milliseconds < 60000 ? `${(milliseconds / 1000).toFixed(1)} 秒` : `${(milliseconds / 60000).toFixed(1)} 分钟`

function period(days: number) {
  const end = new Date(Date.now() + 8 * 3600000).toISOString().slice(0, 10)
  const start = new Date(Date.parse(end) - (days - 1) * 86400000).toISOString().slice(0, 10)
  return { start, end }
}

const activePeriod = ref(period(30))
const inputs = reactive(period(30))
const preset = ref<number | null>(30)
const dashboard = shallowRef<Snapshot | null>(null)
const insights = shallowRef<{previous:Record<string,number>; from:string; to:string; turns:TurnRow[]; limited:boolean}>()
const analysis = ref<InstanceType<typeof AgentInsights>>()
const insightError = ref('')
const insightPeriod = ref('')
const loading = ref(false)
function change(key:string) {
  const old = insights.value?.previous[key]
  const current = dashboard.value?.summary[key]
  if (old == null || current == null) return '—'
  if (current === old) return '持平'
  if (old === 0) return '上期为 0'
  return (current > old ? '↑ ' : '↓ ') + formatPercent(Math.abs(current-old)/old)
}
function spark(key:string) {
  const values = dashboard.value?.daily.map(row => Number(row[key as TrendKey])) ?? []
  const top = Math.max(...values,1)
  return values.map((v,i)=>[100*i/Math.max(1,values.length-1),23-21*v/top].join(',')).join(' ')
}
function selectMetric(key:string) {
  trend.value = key as TrendKey
  focusedDate.value = null
  document.getElementById('trend-title')?.scrollIntoView({block:'center'})
}
const definitions:Record<string,string> = {
  orders:'按下单日计数，含已取消订单', order_value_cents:'下单金额合计，不含已取消订单',
  turns:'按创建日期统计的顾客回合',open_tickets:'所选期间新建且当前未结案的工单',
  returns:'期间新建的退换货申请', refund_cents:'期间首次确认的退货退款及取消订单退款'
}
const error = ref('')
const dateError = ref('')
const trend = ref<TrendKey>('orders')
const trendMode = ref<'line' | 'column'>('line')
const distributionMode = ref<'ring' | 'bar'>('ring')
const focusedDate = ref<string | null>(null)
const workerAlert = ref('')
async function checkWorkers(signal: AbortSignal) {
  try {
    const response = await fetch('/api/v1/health/workers', { signal, cache: 'no-store' })
    const state = await response.json()
    if (signal.aborted) return
    workerAlert.value = response.ok ? '' : state.online === 0
      ? '智能客服离线，顾客仍可转人工。请检查 Worker。'
      : `客服队列异常，最久等待 ${state.oldest_wait_seconds} 秒，过期任务 ${state.expired_leases} 条。`
  } catch { if (!signal.aborted) workerAlert.value = '暂时无法获取智能客服运行状态。' }
}
let refreshTimer: ReturnType<typeof setInterval> | undefined
let controller: AbortController | undefined

const metrics = [
  { key: 'orders', label: '订单数', icon: PhReceipt, tone: 'blue' },
  { key: 'order_value_cents', label: '订单金额', icon: PhWallet, tone: 'teal', currency: true },
  { key: 'turns', label: '客服回合', icon: PhActivity, tone: 'violet' },
  { key: 'open_tickets', label: '待处理工单', icon: PhHeadset, tone: 'amber' },
  { key: 'returns', label: '售后申请', icon: PhPackage, tone: 'blue' },
  { key: 'refund_cents', label: '已记录退款', icon: PhWallet, tone: 'violet', currency: true },
]
const chartTabs: { key: TrendKey; label: string; tone: string }[] = [
  { key:'order_value_cents', label:'订单金额', tone:'teal' },
  { key:'returns', label:'售后申请', tone:'blue' },
  { key:'open_tickets', label:'待处理工单', tone:'amber' },
  { key: 'orders', label: '订单', tone: 'blue' }, { key: 'turns', label: '客服回合', tone: 'violet' },
  { key: 'tickets', label: '人工工单', tone: 'teal' }, { key: 'refund_cents', label: '退款金额', tone: 'amber' },
]
const distributions = [
  { key: 'orders', label: '订单状态', tone: 'blue', ring: true }, { key: 'shipments', label: '运单状态', tone: 'teal', ring: true },
  { key: 'tickets', label: '工单状态', tone: 'amber', ring: true }, { key: 'returns', label: '售后进度', tone: 'violet', ring: true },
  { key: 'turns', label: '客服回合状态', tone: 'blue', ring: true }, { key: 'routers', label: '客服路由', tone: 'violet', ring: true },
  { key: 'categories', label: '当前在售品类', tone: 'teal' }, { key: 'knowledge', label: '当前生效知识', tone: 'blue' },
  { key: 'review_scenarios', label: '评测场景', tone: 'violet' },
]
const qualityLabels = [
  { key: 'business_accuracy', label: '业务正确率' }, { key: 'missed_escalation', label: '漏转人工率' },
  { key: 'incorrect_escalation', label: '误转人工率' }, { key: 'repeat_contact', label: '重复咨询率' },
  { key: 'automatic_resolution', label: '自动解决率' }, { key: 'top3_sku', label: '图片候选 Top 3' },
  { key: 'p95_ms', label: '客服回合 P95', samples: 'latency_samples' },
  { key: 'human_first_response_p95_ms', label: '人工首响 P95', samples: 'human_first_response_samples' },
]
const activeChart = computed(() => chartTabs.find(tab => tab.key === trend.value)!)
const trendValues = computed(() => dashboard.value?.daily.map(row => row[trend.value]) ?? [])
const maxValue = computed(() => Math.max(1, ...trendValues.value))
const tickDays = computed(() => {
  const days = dashboard.value?.daily ?? []
  return Array.from(new Set([0, Math.floor((days.length - 1) / 3), Math.floor((days.length - 1) * 2 / 3), days.length - 1]))
    .filter(index => index >= 0 && index < days.length).map(index => days[index].date)
})
const selectedIndex = computed(() => dashboard.value?.daily.findIndex(row => row.date === focusedDate.value) ?? -1)
const selectedDay = computed(() => dashboard.value?.daily[selectedIndex.value])
const reportHref = computed(() => dashboard.value ? `/api/v1/admin/analytics/report?${new URLSearchParams({
  start: dashboard.value.start, end: dashboard.value.end,
})}` : '')

function trendValue(value: number) { return trend.value.endsWith('_cents') ? money(value) : formatNumber(value) }

function movePoint(event: KeyboardEvent, direction: -1 | 1) {
  const button = event.currentTarget as HTMLButtonElement
  const sibling = direction === -1 ? button.previousElementSibling : button.nextElementSibling
  if (sibling instanceof HTMLButtonElement) sibling.focus()
}

async function refresh(replace = false) {
  if (loading.value && !replace) return
  controller?.abort()
  const current = new AbortController()
  controller = current
  loading.value = true
  try {
    void checkWorkers(current.signal)
    const snapshot = await api<Snapshot>(`/admin/analytics?${new URLSearchParams(activePeriod.value)}`, { signal: current.signal })
    if (current === controller) {
      dashboard.value = snapshot
      error.value = ''
      const range = new URLSearchParams({start:snapshot.start,end:snapshot.end}).toString()
      if (range !== insightPeriod.value) {
        insights.value = undefined
        focusedDate.value = null
        insightPeriod.value = range
      }
      try {
        const details = await api<NonNullable<typeof insights.value>>('/admin/analytics/insights?' + range, {signal:current.signal})
        if (current === controller) {
          insights.value = details
          insightError.value = ''
        }
      } catch (reason) {
        if (current === controller) insightError.value = messageFor(reason)
      }
    }
  } catch (reason) {
    if (current === controller && !current.signal.aborted) error.value = messageFor(reason)
  } finally {
    if (current === controller) loading.value = false
  }
}

function choose(days: number) {
  preset.value = days
  activePeriod.value = period(days)
  Object.assign(inputs, activePeriod.value)
  dateError.value = ''
  focusedDate.value = null
  void refresh(true)
}

function applyRange() {
  const days = (Date.parse(inputs.end) - Date.parse(inputs.start)) / 86400000
  if (!Number.isFinite(days) || days < 0 || days >= 90) {
    dateError.value = '请选择有效日期，跨度最多 90 天。'
    return
  }
  dateError.value = ''
  preset.value = null
  focusedDate.value = null
  activePeriod.value = { ...inputs }
  void refresh(true)
}

function visibleRefresh() {
  if (!document.hidden) {
    if (preset.value) {
      const next = period(preset.value)
      if (next.end !== activePeriod.value.end) {
        const unchanged = inputs.start === activePeriod.value.start && inputs.end === activePeriod.value.end
        activePeriod.value = next
        if (unchanged) Object.assign(inputs, next)
      }
    }
    void refresh()
  }
}

function qualityValue(key: string, samples?: string) {
  const numbers = dashboard.value!.quality
  const measure = numbers[key]
  if (typeof measure === 'object' && measure !== null) {
    return { value: measure.rate === null ? '—' : formatPercent(measure.rate), total: measure.total }
  }
  return { value: typeof measure === 'number' ? formatTime(measure) : '—',
    total: samples ? Number(numbers[samples] ?? 0) : 0 }
}

onMounted(() => {
  void refresh()
  refreshTimer = setInterval(visibleRefresh, 15000)
  document.addEventListener('visibilitychange', visibleRefresh)
})
onUnmounted(() => {
  clearInterval(refreshTimer)
  controller?.abort()
  document.removeEventListener('visibilitychange', visibleRefresh)
})
</script>

<template>
  <section class="analytics-view" aria-labelledby="analytics-title">
    <header class="page-heading analytics-heading">
      <div><h1 id="analytics-title">经营数据看板</h1>
        <p class="analytics-freshness"><span aria-hidden="true"></span>{{ dashboard ? `更新于 ${dateFormatter.format(new Date(dashboard.as_of))} · 每 15 秒刷新` : '按北京时间统计' }}</p>
        <small v-if="dashboard?.market_demo_orders">本期含 {{ formatNumber(dashboard.market_demo_orders) }} 笔商城模拟订单，金额仅供演示。</small>
      </div>
      <div class="actions">
        <button class="button-secondary" :disabled="loading" :aria-busy="loading" @click="refresh(true)"><PhArrowClockwise aria-hidden="true" :size="17" :class="{ 'analytics-refreshing': loading }" />刷新数据</button>
        <a v-if="reportHref" class="link-button analytics-download" :href="reportHref" download><PhDownloadSimple aria-hidden="true" :size="17" />下载 CSV 报表</a>
      </div>
    </header>

    <form class="panel analytics-toolbar" @submit.prevent="applyRange">
      <div class="analytics-segment" aria-label="快捷日期">
        <button v-for="days in [7, 30, 90]" :key="days" type="button" class="button-text" :aria-pressed="preset === days" @click="choose(days)">近 {{ days }} 天</button>
      </div>
      <div class="actions analytics-range">
        <label>起始日期<input v-model="inputs.start" type="date" required /></label>
        <label>结束日期<input v-model="inputs.end" type="date" required /></label>
        <button class="button-secondary">应用</button>
      </div>
      <p v-if="dateError" role="alert" class="error">{{ dateError }}</p>
    </form>
    <p v-if="workerAlert" class="error analytics-error" role="alert">{{ workerAlert }}</p>
    <p v-if="error" class="error analytics-error" role="alert">{{ error }}</p>
    <LoadingShape v-if="!dashboard && loading" kind="dashboard" label="正在汇总经营数据…" />

    <template v-if="dashboard">
      <div class="analytics-metrics">
        <article v-for="(metric, index) in metrics" :key="metric.key" class="panel analytics-metric" :data-tone="metric.tone"
          :style="{ '--metric-delay': `${index * 32}ms` }">
          <header><span>{{ metric.label }}</span><span class="analytics-metric-icon"><component :is="metric.icon" :size="19" weight="duotone" aria-hidden="true" /></span></header>
          <strong :key="dashboard.summary[metric.key]" class="numeric">{{ metric.currency ? money(dashboard.summary[metric.key]) : formatNumber(dashboard.summary[metric.key]) }}</strong>
          <svg class="spark" viewBox="0 0 100 25" preserveAspectRatio="none" aria-hidden="true"><polyline :points="spark(metric.key)" fill="none" stroke="currentColor" stroke-width="1.8" vector-effect="non-scaling-stroke" /></svg>
          <button class="button-text compare-period" :title="definitions[metric.key]" :aria-label="'查看' + metric.label + '趋势，' + definitions[metric.key]" @click="selectMetric(metric.key)">较上期 {{ change(metric.key) }} ›</button>
          <small v-if="metric.key === 'order_value_cents'">已登记实付 {{ money(dashboard.summary.paid_cents) }}</small>
          <small v-else-if="metric.key === 'open_tickets'">首响超时 {{ formatNumber(dashboard.summary.overdue_tickets) }} 单</small>
        </article>
      </div>

      <small v-if="insights" class="muted">上期 {{ insights.from }} 至 {{ insights.to }} · 点击环比查看对应趋势</small>
      <p v-if="insightError" role="alert" class="error">专项分析获取失败 · {{ insightError }}</p>
      <div class="analytics-main-grid">
        <section class="panel analytics-trend" aria-labelledby="trend-title" :data-tone="activeChart.tone">
          <header class="analytics-panel-heading">
            <div><h2 id="trend-title">经营趋势</h2><p>{{ dashboard.start }} 至 {{ dashboard.end }}</p></div>
            <PhChartLineUp :size="23" weight="duotone" aria-hidden="true" />
          </header>
          <div class="analytics-chart-controls">
            <div class="analytics-segment" role="group" aria-label="趋势指标">
              <button v-for="option in chartTabs" :key="option.key" type="button" class="button-text" :aria-pressed="trend === option.key" @click="trend = option.key">{{ option.label }}</button>
            </div>
            <div class="analytics-segment" role="group" aria-label="趋势图形">
              <button type="button" class="button-text" :aria-pressed="trendMode === 'line'" @click="trendMode = 'line'">折线图</button>
              <button type="button" class="button-text" :aria-pressed="trendMode === 'column'" @click="trendMode = 'column'">柱状图</button>
            </div>
          </div>
          <div v-if="trendValues.some(value => value > 0)" class="analytics-figure">
            <div class="analytics-axis" aria-hidden="true"><span>{{ trendValue(maxValue) }}</span><span>{{ trendValue(0) }}</span></div>
            <div :key="`${trend}:${trendMode}`" class="analytics-plot" :class="{ 'analytics-line-mode': trendMode === 'line' }" :style="{ '--points': dashboard.daily.length }">
              <AnalyticsTrendLine v-if="trendMode === 'line'" :values="trendValues" :maximum="maxValue" :selected-index="selectedIndex" :tone="activeChart.tone" />
              <button v-for="(row, index) in dashboard.daily" :key="row.date" type="button" class="analytics-bar"
                :class="{ selected: focusedDate === row.date }"
                :aria-label="`${row.date} ${activeChart.label} ${trendValue(row[trend])}`"
                :title="`${row.date} · ${trendValue(row[trend])}`"
                :tabindex="index === Math.max(0, selectedIndex) ? 0 : -1"
                @click="focusedDate = row.date; if (trend === 'turns') analysis?.by(row.date)" @focus="focusedDate = row.date" @pointerenter="focusedDate = row.date"
                @keydown.left.prevent="movePoint($event, -1)" @keydown.right.prevent="movePoint($event, 1)">
                <span v-if="trendMode === 'column'" :style="{ height: `${(row[trend] / maxValue) * 100}%` }"></span>
              </button>
            </div>
            <div class="analytics-ticks" aria-hidden="true"><span v-for="day in tickDays" :key="day">{{ day.slice(5) }}</span></div>
          </div>
          <p v-else class="analytics-empty">所选日期内暂无{{ activeChart.label }}数据。</p>
          <p class="analytics-chart-caption" aria-live="polite">{{ selectedDay ? `${selectedDay.date} · ${activeChart.label} ${trendValue(selectedDay[trend])}` : '选择任意日期查看数值' }}</p>
        </section>

        <section class="panel analytics-overview" aria-labelledby="activity-title">
          <header class="analytics-panel-heading"><div><h2 id="activity-title">运营速览</h2><p>库存与知识库取当前状态</p></div><PhClock :size="23" weight="duotone" aria-hidden="true" /></header>
          <dl>
            <div><dt>在售商品</dt><dd>{{ formatNumber(dashboard.summary.active_products) }}</dd></div>
            <div><dt>低库存商品（≤ 5 件）</dt><dd>{{ formatNumber(dashboard.summary.low_stock) }}</dd></div>
            <div><dt>在线会话</dt><dd>{{ formatNumber(dashboard.summary.conversations) }}</dd></div>
            <div><dt>图片咨询</dt><dd>{{ formatNumber(dashboard.summary.image_turns) }}</dd></div>
            <div><dt>引用政策的回复</dt><dd>{{ formatNumber(dashboard.summary.policy_replies) }}</dd></div>
            <div><dt>生效知识条目</dt><dd>{{ formatNumber(dashboard.summary.published_articles) }}</dd></div>
          </dl>
        </section>
      </div>

      <section class="analytics-distribution-section" aria-labelledby="distribution-title">
        <header class="analytics-distribution-heading">
          <h2 id="distribution-title">业务分布</h2>
          <div class="analytics-segment" role="group" aria-label="状态分布图形">
            <button type="button" class="button-text" :aria-pressed="distributionMode === 'ring'" @click="distributionMode = 'ring'">环形图</button>
            <button type="button" class="button-text" :aria-pressed="distributionMode === 'bar'" @click="distributionMode = 'bar'">条形图</button>
          </div>
        </header>
        <div class="analytics-distributions">
          <section v-for="panel in distributions" :key="panel.key" class="panel analytics-breakdown" :data-tone="panel.tone" :aria-label="panel.label">
            <header class="analytics-panel-heading"><h3>{{ panel.label }}</h3></header>
            <AnalyticsDistribution :drillable="!!insights && ['turns','routers'].includes(panel.key)" @choose="value => analysis?.breakdown(panel.key,value)" :title="panel.label" :items="dashboard.breakdown[panel.key]" :mode="panel.ring ? distributionMode : 'bar'" />
          </section>
        </div>
      </section>

      <AgentInsights v-if="insights" ref="analysis" :period="insightPeriod" :turns="insights.turns" :limited="insights.limited" />
      <section class="panel analytics-quality" aria-labelledby="quality-title">
        <header class="analytics-panel-heading">
          <div><h2 id="quality-title">客服质量</h2><p>正式评审 {{ formatNumber(dashboard.release_gate.reviewed_samples) }} 条</p></div>
          <span class="status" :data-state="dashboard.release_gate.passed ? 'resolved' : 'pending'">{{ dashboard.release_gate.passed ? '上线门槛已达标' : '上线门槛未达标' }}</span>
        </header>
        <div class="analytics-quality-grid">
          <div v-for="item in qualityLabels" :key="item.key">
            <span>{{ item.label }}</span><strong class="numeric">{{ qualityValue(item.key, item.samples).value }}</strong>
            <small>{{ formatNumber(qualityValue(item.key, item.samples).total) }} 条样本</small>
          </div>
        </div>
      </section>

      <details class="panel analytics-report-table">
        <summary>查看每日业务明细</summary>
        <div class="table-scroll"><table><thead><tr><th>日期</th><th>订单数</th><th>订单金额</th><th>客服回合</th><th>工单</th><th>售后</th><th>退款金额</th></tr></thead>
          <tbody><tr v-for="row in dashboard.daily" :key="row.date"><td>{{ row.date }}</td><td>{{ formatNumber(row.orders) }}</td><td>{{ money(row.order_value_cents) }}</td><td>{{ formatNumber(row.turns) }}</td><td>{{ formatNumber(row.tickets) }}</td><td>{{ formatNumber(row.returns) }}</td><td>{{ money(row.refund_cents) }}</td></tr></tbody>
        </table></div>
      </details>
    </template>
  </section>
</template>

<style scoped>
.analytics-view { display: grid; gap: 1rem; }
.analytics-heading { margin-bottom: .15rem; align-items: end; }
.analytics-heading h1 { letter-spacing: -.035em; }
.analytics-heading .actions > *, .analytics-download { display: inline-flex; align-items: center; gap: .5rem; }
.analytics-freshness { display: flex; align-items: center; gap: .5rem; font-variant-numeric: tabular-nums; }
.analytics-freshness span { width: 7px; height: 7px; border-radius: 50%; background: var(--chart-teal); }
.analytics-download { background: var(--tint); color: var(--brand-deep); border: 1px solid var(--tint-border); }
.analytics-toolbar { display: flex; align-items: end; justify-content: space-between; flex-wrap: wrap; gap: .75rem; padding: .85rem 1rem; }
.analytics-range { align-items: end; }
.analytics-range label { display: grid; gap: .25rem; font-size: .75rem; color: var(--muted); }
.analytics-range input { min-width: 9rem; font-variant-numeric: tabular-nums; }
.analytics-segment { display: flex; flex-wrap: wrap; gap: .25rem; }
.analytics-segment button { font-size: .82rem; white-space: nowrap; padding-inline: .7rem; }
.analytics-segment button[aria-pressed='true'] { background: var(--tint); border-color: var(--tint-border); color: var(--brand-deep); }
.analytics-metrics { display: grid; grid-template-columns: repeat(6, minmax(0, 1fr)); gap: .7rem; }
.analytics-view [data-tone] { --chart-color: var(--chart-blue); --chart-soft: var(--chart-blue-soft); --chart-dark: var(--chart-blue-dark); }
.analytics-view [data-tone='teal'] { --chart-color: var(--chart-teal); --chart-soft: var(--chart-teal-soft); --chart-dark: var(--chart-teal-dark); }
.analytics-view [data-tone='violet'] { --chart-color: var(--chart-violet); --chart-soft: var(--chart-violet-soft); --chart-dark: var(--chart-violet-dark); }
.analytics-view [data-tone='amber'] { --chart-color: var(--chart-amber); --chart-soft: var(--chart-amber-soft); --chart-dark: var(--chart-amber-dark); }
.spark { width:100%; display:block; color:var(--chart-color); height:1.6rem }
.analytics-view .analytics-metric .compare-period { font-size:.76rem; padding:.2rem .35rem; margin-block:.3rem; display:block; color:var(--chart-dark); white-space:normal; height:auto }
.analytics-metric { min-width: 0; min-height: 8rem; padding: .8rem .9rem; }
.analytics-metric header { display: flex; justify-content: space-between; align-items: center; gap: .35rem; color: var(--muted); font-size: .8rem; }
.analytics-metric-icon { display: grid; flex: 0 0 32px; height: 32px; place-items: center; border-radius: .65rem; background: var(--chart-soft); color: var(--chart-dark); }
.analytics-metric > strong { display: block; overflow-wrap: anywhere; margin-block: .35rem .2rem; font-size: clamp(1.2rem, 2vw, 1.88rem); line-height: 1.2; letter-spacing: -.025em; font-variant-numeric: tabular-nums; }
.analytics-metric small, .analytics-panel-heading p, .analytics-chart-caption { color: var(--muted); font-size: .76rem; }
.analytics-main-grid { display: grid; grid-template-columns: minmax(0, 2.4fr) minmax(14rem, 1fr); gap: .85rem; }
.analytics-panel-heading { display: flex; align-items: flex-start; justify-content: space-between; gap: .75rem; margin-bottom: .8rem; }
.analytics-panel-heading :is(h2, h3) { font-size: 1.04rem; letter-spacing: -.015em; }
.analytics-panel-heading p { margin-top: .2rem; }
.analytics-panel-heading > svg { color: var(--brand); flex: none; }
.analytics-trend, .analytics-overview, .analytics-breakdown, .analytics-quality { min-width: 0; padding: 1rem; }
.analytics-chart-controls { display: flex; justify-content: space-between; gap: .5rem; flex-wrap: wrap; }
.analytics-figure { display: grid; grid-template-columns: minmax(2rem, auto) minmax(0, 1fr); grid-template-rows: 11rem auto; gap: .3rem .5rem; margin-top: .95rem; }
.analytics-axis { display: flex; flex-direction: column; justify-content: space-between; color: var(--muted); font-size: .65rem; text-align: end; }
.analytics-plot { position: relative; display: grid; grid-template-columns: repeat(var(--points), minmax(0, 1fr)); gap: clamp(1px, .34vw, 4px); align-items: end; border-block: 1px solid var(--chart-grid); background: repeating-linear-gradient(to top, transparent 0 calc(25% - 1px), var(--chart-grid) calc(25% - 1px) 25%); }
.analytics-line-mode { gap: 0; }
.analytics-view .analytics-bar { position: relative; display: flex; align-items: end; height: 100%; min-width: 0; padding: 0; border: 0; background: none; box-shadow: none; transform: none; border-radius: 3px 3px 0 0; backdrop-filter: none; -webkit-backdrop-filter: none; }
.analytics-view .analytics-bar::before, .analytics-view .analytics-bar::after { display: none; }
.analytics-bar span { width: 100%; background: linear-gradient(0deg, var(--chart-dark), var(--chart-color)); opacity: .82; border-radius: 3px 3px 0 0; }
.analytics-bar:is(:hover, :focus-visible, .selected) { outline: 1px solid var(--chart-color); outline-offset: 1px; }
.analytics-line-mode .analytics-bar:not(:focus-visible) { outline: none; }
.analytics-bar:is(:hover, :focus-visible, .selected) span { opacity: 1; }
.analytics-ticks { display: flex; justify-content: space-between; grid-column: 2; font-size: .66rem; color: var(--muted); }
.analytics-chart-caption { min-height: 1.2rem; margin-top: .55rem; }
.analytics-empty { display: grid; place-items: center; min-height: 12rem; color: var(--muted); }
.analytics-overview dl { display: grid; gap: 0; }
.analytics-overview dl > div { padding: .7rem 0; display: flex; justify-content: space-between; gap: .4rem; border-bottom: 1px solid var(--line); }
.analytics-overview dl > div:last-child { border-bottom: 0; }
.analytics-overview dt { font-size: .84rem; color: var(--muted); }
.analytics-overview dd { font-weight: 650; font-variant-numeric: tabular-nums; }
.analytics-distributions { display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)); gap: .85rem; }
.analytics-distribution-heading { display: flex; align-items: center; justify-content: space-between; gap: .6rem; margin-bottom: .65rem; }
.analytics-distribution-heading h2 { font-size: 1.12rem; }
.analytics-quality-grid { display: grid; grid-template-columns: repeat(4, minmax(0, 1fr)); gap: .65rem; }
.analytics-quality-grid div { display: grid; gap: .2rem; padding: .7rem .8rem; border: 1px solid var(--line); border-radius: .8rem; background: var(--surface-panel); font-size: .81rem; }
.analytics-quality-grid strong { font-size: 1.3rem; }
.analytics-quality-grid small { color: var(--muted); }
.analytics-report-table summary { padding: .9rem 1rem; font-weight: 600; cursor: pointer; }
.analytics-error { margin: 0; }
@media (prefers-reduced-motion: no-preference) {
  .analytics-metric {
    animation: analytics-card-enter .26s var(--ease) var(--metric-delay, 0ms) backwards;
    transition: translate .18s var(--ease), box-shadow .18s var(--ease), border-color .18s var(--ease);
  }
  .analytics-breakdown { transition: box-shadow .18s var(--ease), border-color .18s var(--ease); }
  .analytics-heading .actions > *, .analytics-range button, .analytics-segment button {
    transition: translate .16s var(--ease), scale .14s var(--ease), background-color .18s var(--ease), border-color .18s var(--ease), box-shadow .18s var(--ease);
  }
  .analytics-heading .actions > :not(:disabled):active, .analytics-range button:active, .analytics-segment button:active { scale: .97; }
  .analytics-plot { animation: analytics-chart-enter .24s var(--ease) backwards; }
  .analytics-plot .analytics-bar span { transition: height .25s var(--ease), opacity .16s ease; }
  .analytics-refreshing { animation: analytics-refresh .8s linear infinite; }
}
@media (hover: hover) and (pointer: fine) and (prefers-reduced-motion: no-preference) {
  .analytics-metric:hover { translate: 0 -3px; border-color: var(--tint-border); box-shadow: var(--shadow-md); }
  .analytics-breakdown:hover { border-color: var(--tint-border); box-shadow: var(--shadow-sm); }
  .analytics-heading .actions > :not(:disabled):hover, .analytics-range button:hover, .analytics-segment button:hover {
    translate: 0 -1px; border-color: var(--tint-border);
  }
}
@keyframes analytics-card-enter {
  from { opacity: .65; transform: translateY(6px); }
  to { opacity: 1; transform: translateY(0); }
}
@keyframes analytics-number-enter {
  from { opacity: .64; transform: translateY(3px); }
  to { opacity: 1; transform: translateY(0); }
}
@keyframes analytics-chart-enter {
  from { opacity: .68; transform: translateY(4px); }
  to { opacity: 1; transform: translateY(0); }
}
@keyframes analytics-refresh { to { transform: rotate(360deg); } }
@media (max-width: 1130px) { .analytics-metrics { grid-template-columns: repeat(3, minmax(0, 1fr)); } }
@media (max-width: 820px) {
  .analytics-main-grid { grid-template-columns: repeat(2, minmax(0, 1fr)); }
  .analytics-trend { grid-column: 1 / -1; }
  .analytics-overview { grid-column: 1 / -1; }
  .analytics-overview dl { grid-template-columns: 1fr 1fr; gap: 0 1rem; }
  .analytics-distributions, .analytics-quality-grid { grid-template-columns: repeat(2, minmax(0, 1fr)); }
}
@media (max-width: 540px) {
  .analytics-heading { align-items: flex-start; }
  .analytics-range { gap: .45rem; }
  .analytics-range label { width: calc(50% - .35rem); }
  .analytics-range input { min-width: 0; width: 100%; }
  .analytics-metrics { grid-template-columns: repeat(2, minmax(0, 1fr)); }
  .analytics-distributions { grid-template-columns: 1fr; }
}
</style>
