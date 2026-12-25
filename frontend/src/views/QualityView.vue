<script setup lang="ts">
import AgentFlow, {type TraceSpan} from '../components/AgentFlow.vue'
import { askConfirm } from '../experience'
import EmptyResult from '../components/EmptyResult.vue'
import LoadingShape from '../components/LoadingShape.vue'
import { onMounted, ref } from 'vue'
import { useRoute } from 'vue-router'
import { api } from '../api'
import { write } from '../session'
import { dateTime, messageFor } from '../workspace'

type Review = { query: string; expected: string | null }
type Result = { actual: string[]; passed: boolean; ms: number; checked_at: string; mode: string }
type Row = { id: string; question: string; created_at: string; issue: boolean; status: string; elapsed_ms: number | null;
  feedback: boolean | null; case: Review | null; result: Result | null }
type Span = TraceSpan & { name: string; status: string; ms: number; offset_ms?: number; error?: string; parent?: number | null;
  diagnostics?: { reason: string; best_article?: string; best_score?: number; threshold?: number; candidates: number };
  intents?: string[]; articles?: string[]; timings?: Record<string, number>; mode?: string; router?: string }
type Detail = Row & { history?: {role:string; text:string; at:string; current:boolean}[]; answer: string; error: string | null; attempts: { attempt: number; outcome: string; error?: string; spans: Span[] }[];
  tools: { name: string; status: string; ms: number; attempts: number }[] }
const rows = ref<Row[]>([])
const selected = ref<Detail>()
const busy = ref(false)
const error = ref('')
const page = ref(1)
const more = ref(false)
const filter = ref('')
const queryId = useRoute().query.id
const id = ref(typeof queryId === 'string' ? queryId : '')
const question = ref('')
const expected = ref('')
const reject = ref(false)
const articles = ref<{article_key: string; title: string}[]>([])
const names: Record<string,string> = { supervisor:'任务调度', verifier:'结果核验', 'model.usage':'模型用量', queue: '排队', context: '加载上下文', router: '路由', reply: '组织回复', commit: '事务提交',
  embedding: '查询向量', bm25: '关键词召回', rerank: '候选精排', retrieval: '知识检索', faq: '政策问答', candidates: '知识筛选', vector: '向量召回', rewrite: '查询改写', planning: '任务规划',
  product: '商品推荐', order: '订单查询', image: '图片识别', handoff: '人工交接', ticket: '工单查询', action: '订单操作',
  completed: '完成', failed: '失败', queued: '排队中', running: '处理中', expired: '已过期', superseded: '已中止' }
const base = '/admin/quality'
function spanShare(spans: Span[], span: Span) {
  const max = Math.max(1, ...spans.map(item => Number(item.call_ms ?? item.ms ?? 0)))
  const value = Number(span.call_ms ?? span.ms ?? 0)
  return Math.max(value > 0 ? 3 : 0, Math.min(100, Math.round((value / max) * 100)))
}
async function perform(fn: () => Promise<void>) {
  if (busy.value) return
  error.value = ''
  busy.value = true
  try { await fn() } catch (reason) { error.value = messageFor(reason) }
  finally { busy.value = false }
}
async function selectRow(turnId: string) {
  const row = await api<Detail>(base + '/' + turnId)
  selected.value = row
  question.value = row.case?.query ?? row.question
  expected.value = row.case?.expected ?? ''
  reject.value = Boolean(row.case && row.case.expected === null)
  rows.value = rows.value.map(r => r.id === row.id ? row : r)
}
function refresh(number = 1) {
  void perform(async () => {
    selected.value = undefined
    const params = new URLSearchParams({ page: String(number), id: id.value.trim() })
    if (filter.value) params.set(filter.value, '1')
    const data = await api<{items: Row[]; more: boolean}>(base + '?' + params)
    page.value = number
    rows.value = data.items
    more.value = data.more
    if (data.items.length) await selectRow(data.items[0].id)
  })
}
async function review(action: 'save' | 'remove' | 'replay') {
  const row = selected.value
  if (!row) return
  if (action === 'remove' && !await askConfirm({title:'移出样本集？',detail:'该回合将不再参与知识回归，原始对话仍会保留。',action:'确认移出',danger:true})) return
  void perform(async () => {
    const url = base + '/' + row.id
    if (action === 'remove') await write(url + '/case', 'DELETE')
    else {
      if (action === 'save') await write(url + '/case', 'PUT', {query: question.value, expected: reject.value ? null : expected.value})
      await write(url + '/replay', 'POST')
    }
    await selectRow(row.id)
    if (action === 'remove' && filter.value === 'cases') {
      rows.value = rows.value.filter(r => r.id !== row.id)
      selected.value = undefined
    }
  })
}
onMounted(() => {
  refresh()
  void api<{items: typeof articles.value}>('/admin/kb/articles').then(v => articles.value = v.items).catch(() => {})
})
</script>

<template>
  <header class="page-heading"><div><h1>客服质量</h1><p>查看执行耗时、顾客反馈和知识检索回归结果。</p></div>
    <button class="button-secondary" :disabled="busy" @click="refresh(page)">刷新</button></header>
  <form class="actions filters" @submit.prevent="refresh()">
    <select v-model="filter" aria-label="回合筛选" :disabled="busy" @change="refresh()">
      <option value="">全部回合</option><option value="issues">待排查</option><option value="cases">回归样本</option>
    </select>
    <input v-model="id" placeholder="按完整回合 ID 查找" aria-label="回合 ID" />
    <button class="button-secondary" :disabled="busy">查询</button>
  </form>
  <p v-if="error" role="alert" class="error">{{ error }}</p>
  <div class="quality">
    <section class="panel logbook" aria-label="对话回合">
      <LoadingShape v-if="busy && !rows.length" label="正在加载回合…" />
      <EmptyResult v-else-if="!rows.length" text="没有匹配的回合" reset @reset="id = ''; filter = ''; refresh()" />
      <button v-for="row in rows" :key="row.id" class="entry button-text" :aria-current="row.id === selected?.id"
        :disabled="busy" @click="perform(() => selectRow(row.id))">
        <span>{{ row.question || '图片消息' }}</span>
        <small>{{ dateTime(row.created_at) }} · {{ row.issue ? '待排查' : names[row.status] }} {{ row.elapsed_ms ?? '—' }} ms</small>
        <small v-if="row.case">{{ row.result ? (row.result.passed ? '回归通过' : '回归失败') : '待回归' }}</small>
      </button>
      <div class="actions panel-body"><button class="button-text" :disabled="page === 1 || busy" @click="refresh(page-1)">上一页</button>
        <span>{{ page }}</span><button class="button-text" :disabled="!more || busy" @click="refresh(page+1)">下一页</button></div>
    </section>
    <section v-if="selected" class="panel detail" aria-label="执行详情">
      <div class="panel-heading"><h2>执行详情</h2><small>{{ selected.feedback === null ? '暂无反馈' : selected.feedback ? '顾客已解决' : '顾客未解决' }}</small></div>
      <div class="panel-body">
        <small class="mono">{{ selected.id }}</small>
        <h3>{{ selected.question || '图片消息' }}</h3>
        <p class="document-text">{{ selected.answer || selected.error || names[selected.status] }}</p>
        <details v-if="selected.history?.length" class="history"><summary>查看会话上下文 · {{ selected.history.length }} 条</summary>
          <article v-for="(entry,index) in selected.history" :key="index" :class="{current:entry.current}">
            <small>{{ entry.role === 'customer' ? '顾客' : entry.role === 'staff' ? '人工客服' : '千姬客服' }} · {{ dateTime(entry.at) }}</small>
            <p class="document-text">{{ entry.text || '图片消息' }}</p>
          </article>
        </details>
        <div v-for="run in selected.attempts" :key="run.attempt" class="run">
          <h3>{{ run.attempt ? '第 ' + run.attempt + ' 次执行' : '直接接管' }} · {{ names[run.outcome] ?? run.outcome }} {{ run.error }}</h3>
          <AgentFlow :spans="run.spans" />
          <div v-for="(span, i) in run.spans" :key="i" class="stage" :class="{ nested: span.parent != null }">
            <span>{{ span.name.startsWith("agent.") ? (names[span.name.slice(6)] ?? span.name.slice(6)) + "专家" : names[span.name] ?? span.name }}</span><small>{{ span.error || span.mode || span.router || span.status }}</small>
            <strong>{{ span.call_ms ?? span.ms }} ms</strong>
            <div class="stage-bar full" aria-hidden="true"><i :style="{ width: `${spanShare(run.spans, span)}%` }"></i></div>
            <small v-if="span.intents?.length" class="full">意图 {{ span.intents.join('、') }}</small>
            <small v-if="span.diagnostics" class="full">
              {{ span.diagnostics.reason === 'no_candidates' ? '没有召回候选' : span.diagnostics.reason === 'below_threshold' ? '候选未达阈值' : '有匹配证据' }}
              · {{ span.diagnostics.candidates }} 个候选
              <template v-if="span.diagnostics.best_article"> · 首位 {{ span.diagnostics.best_article }}</template>
              <template v-if="span.diagnostics.best_score != null"> · 得分 {{ span.diagnostics.best_score }} / 阈值 {{ span.diagnostics.threshold }}</template>
            </small>
            <small v-if="span.articles?.length" class="full">命中 {{ span.articles.join('、') }}</small>
            <small v-if="span.timings?.rerank_ms != null" class="full">BM25 {{ span.timings.bm25_ms }} ms · 向量查询 {{ span.timings.vector_ms }} ms · 精排 {{ span.timings.rerank_ms }} ms</small>
          </div>
        </div>
        <p v-if="!selected.attempts.length" class="muted">本回合暂无执行记录。</p>
        <details v-if="selected.tools.length"><summary>工具审计 · {{ selected.tools.length }}</summary>
          <p v-for="(tool, i) in selected.tools" :key="i">{{ tool.name }} · {{ tool.status }} · {{ tool.attempts }} 次 · {{ tool.ms }} ms</p>
        </details>
        <form v-if="['completed','failed'].includes(selected.status)" class="editor-form review" @submit.prevent="review('save')">
          <h3>知识回归样本</h3>
          <small>仅重放知识检索。请先删去个人信息，保留可独立理解的政策问题。</small>
          <label>评测问题<textarea v-model="question" required maxlength="500" rows="2"></textarea></label>
          <label v-if="!reject">预期文章键<input v-model.trim="expected" list="keys" required maxlength="80" placeholder="选择或输入文章键" /></label>
          <datalist id="keys"><option v-for="a in articles" :key="a.article_key" :value="a.article_key">{{ a.title }}</option></datalist>
          <label class="check"><input type="checkbox" v-model="reject" /> 应当拒答</label>
          <div class="actions"><button :disabled="busy">保存并回归</button>
            <button v-if="selected.case" type="button" class="button-secondary" :disabled="busy" @click="review('replay')">重跑已存样本</button>
            <button v-if="selected.case" type="button" class="button-text" :disabled="busy" @click="review('remove')">移出样本集</button></div>
          <p v-if="selected.result" role="status" :class="{error: !selected.result.passed}">
            {{ selected.result.passed ? '回归通过' : '回归失败' }} · {{ selected.result.actual.join('、') || '无命中' }} · {{ selected.result.ms }} ms · {{ dateTime(selected.result.checked_at) }}
          </p>
        </form>
      </div>
    </section>
  </div>
</template>

<style scoped>
.history { max-height:24rem; overflow:auto }
.history article { padding:.7rem; border-radius:.8rem }
.history .current { background:var(--tint) }
.quality { display:grid; grid-template-columns:minmax(240px, 34%) minmax(0,1fr); gap:18px; align-items:start; margin-top:16px }
.filters { flex-wrap:wrap }
.filters input { width:min(100%,340px) }
.filters select { width:auto }
.logbook { max-height:76vh; overflow:auto; padding:.45rem; display:grid; gap:.22rem; align-content:start }
.entry { display:grid; width:100%; gap:5px; justify-items:start; text-align:left; padding:11px 13px; border:1px solid transparent; border-radius:.85rem; white-space:normal; color:var(--ink); transition:background-color .16s var(--ease), border-color .16s var(--ease) }
.entry:hover { background:var(--surface-strong); border-color:var(--line) }
.entry[aria-current=true] { background:var(--tint); border-color:var(--tint-border); color:var(--brand-deep); box-shadow:none }
.entry span { display:-webkit-box; -webkit-line-clamp:2; -webkit-box-orient:vertical; overflow:hidden; overflow-wrap:anywhere }
.detail { overflow-wrap:anywhere }
.detail h3 { margin:14px 0 8px }
.stage { display:grid; grid-template-columns:1fr auto auto; gap:5px 14px; align-items:baseline; padding:9px 0; border-bottom:1px solid var(--line); font-variant-numeric:tabular-nums }
.stage-bar { height:4px; border-radius:99rem; background:var(--surface-muted); overflow:hidden }
.stage-bar i { display:block; height:100%; border-radius:inherit; background:linear-gradient(90deg, var(--chart-blue), var(--brand)) }
.nested { margin-left:16px }
.full { grid-column:1/-1 }
.review { margin-top:18px; border-top:1px solid var(--line) }
.review .check { display:flex; align-items:center; gap:8px }
.check input { width:auto }
@media(max-width:820px){.quality{grid-template-columns:1fr}.logbook{max-height:32vh}}
</style>
