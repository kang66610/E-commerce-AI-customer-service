<script setup lang="ts">
import { askConfirm } from '../experience'
import EmptyResult from '../components/EmptyResult.vue'
import LoadingShape from '../components/LoadingShape.vue'
import { computed, reactive, ref } from 'vue'
import { api } from '../api'
import { write } from '../session'
import { dateTime, labels, messageFor, useListing } from '../workspace'

type Article = { id: string; article_key: string; topic: string; title?: string; latest_version_no?: number; latest_status?: 'draft' | 'published'; live_version_no?: number }
type Version = {
  id: string; version_no: number; title: string; body: string; aliases: string[]; category: string | null;
  return_rule: { window_hours_after_delivery: number } | null; status: 'draft' | 'published';
  effective_from: string | null; effective_to: string | null;
}
const topics = ['general', 'promotion', 'delivery', 'return', 'account']
const listing = useListing<Article>('/admin/kb/articles', { q: '', topic: '' })
const { filters, items, busy, error, nextCursor, trail } = listing
const article = ref<Article | 'new' | null>(null)
const versions = ref<Version[]>([])
const current = ref<Version | 'new' | null>(null)
const loadingVersions = ref(false)
const saving = ref(false)
const dirty = ref(false)
const saved = ref('')
const actionError = ref('')
const articleForm = reactive({ article_key: '', topic: 'general' })
const versionForm = reactive({ title: '', body: '', aliases: '', category: '', hours: 168 })
let openRequest = 0

type Chunk = { chunk_no: number; heading: string | null; body: string; chars: number; embedded?: boolean }
type PreviewItem = { file: string; chars: number; chunks: number; preview: Chunk[] }
type RetrievalStatus = {
  enabled: boolean; embedding_model: string; embedding_available: boolean;
  reranker_model: string; reranker_available: boolean; dimension: number
}
type Candidate = { article_key: string; title: string; heading: string | null; body: string; version_no: number; score: number }
type DebugResponse = {
  items: { article_key: string; title: string; version_no: number; heading: string | null; body: string; score: number; scores: Record<string, number | null> }[]
  meta: {
    rewritten_query: string; filters: { topics: string[]; category: string }; mode: string; hit: boolean;
    decision: string; timings: Record<string, number>;
    candidates: { bm25: Candidate[]; vector: Candidate[]; rrf: Candidate[]; rerank: Candidate[] }
  }
  status: RetrievalStatus
}
type Insights = {
  window_days: number; queries: number; hits: number; hit_rate: number; answered: number; resolution_rate: number;
  average_latency_ms: number; misses: { query: string; count: number }[];
  stale: { article_key: string; title: string | null; topic: string; version_no: number | null; days_old: number | null; last_hit_at: string | null; reasons: string[] }[];
  chunks: { total: number; embedded: number }; status: RetrievalStatus
}

const tab = ref<'articles' | 'import' | 'debug' | 'insights'>('articles')
const importForm = reactive({ topic: 'general', category: '' })
const importFiles = ref<File[]>([])
const previewItems = ref<PreviewItem[]>([])
const previewErrors = ref<{ file: string; message: string }[]>([])
const previewing = ref(false)
const importing = ref(false)
const importMessage = ref('')
const importError = ref('')
const debugQuery = ref('')
const debugTopic = ref('')
const debugCategory = ref('')
const debugResult = ref<DebugResponse | null>(null)
const debugging = ref(false)
const debugError = ref('')
const insights = ref<Insights | null>(null)
const insightsBusy = ref(false)
const insightsError = ref('')
const chunks = ref<Chunk[]>([])
const chunksLoading = ref(false)
const chunksError = ref('')

function chooseFiles(event: Event) {
  const input = event.target as HTMLInputElement
  importFiles.value = Array.from(input.files ?? [])
  previewItems.value = []
  previewErrors.value = []
  importMessage.value = ''
  importError.value = ''
}

function switchTab(next: 'articles' | 'import' | 'debug' | 'insights') {
  tab.value = next
  if (next === 'insights') void loadInsights()
}

function uploadForm() {
  const form = new FormData()
  form.append('topic', importForm.topic)
  if (importForm.category.trim()) form.append('category', importForm.category.trim())
  for (const file of importFiles.value) form.append('files', file)
  return form
}

async function previewDocuments() {
  if (previewing.value || !importFiles.value.length) return
  previewing.value = true
  importError.value = ''
  importMessage.value = ''
  try {
    const result = await write<{ items: PreviewItem[]; errors: { file: string; message: string }[] }>(
      '/admin/kb/preview', 'POST', uploadForm())
    previewItems.value = result.items
    previewErrors.value = result.errors
  } catch (reason) { importError.value = messageFor(reason) }
  finally { previewing.value = false }
}

async function importDocuments() {
  if (importing.value || !importFiles.value.length) return
  importing.value = true
  importError.value = ''
  importMessage.value = ''
  try {
    const result = await write<{
      items: { article: Article; version_id: string; title: string; chars: number; chunks: number; preview: Chunk[] }[]
      errors: { file: string; message: string }[]
    }>('/admin/kb/documents', 'POST', uploadForm())
    previewItems.value = result.items.map(item => ({
      file: item.title, chars: item.chars, chunks: item.chunks, preview: item.preview,
    }))
    previewErrors.value = result.errors
    importMessage.value = `已导入 ${result.items.length} 份文档，均保存为草稿，审核后可发布。`
    await listing.load()
  } catch (reason) { importError.value = messageFor(reason) }
  finally { importing.value = false }
}

async function runDebug() {
  const query = debugQuery.value.trim()
  if (!query || debugging.value) return
  debugging.value = true
  debugError.value = ''
  try {
    const params = new URLSearchParams({ q: query })
    if (debugTopic.value) params.set('topic', debugTopic.value)
    if (debugCategory.value.trim()) params.set('category', debugCategory.value.trim())
    debugResult.value = await api<DebugResponse>(`/admin/kb/search-debug?${params}`)
  } catch (reason) { debugError.value = messageFor(reason) }
  finally { debugging.value = false }
}

async function loadInsights() {
  insightsBusy.value = true
  insightsError.value = ''
  try { insights.value = await api<Insights>('/admin/kb/insights') }
  catch (reason) { insightsError.value = messageFor(reason) }
  finally { insightsBusy.value = false }
}

function percent(value: number) { return `${(value * 100).toFixed(1)}%` }

async function loadChunks() {
  const item = article.value
  const version = current.value
  if (!item || item === 'new' || !version || version === 'new' || chunksLoading.value) return
  chunksLoading.value = true
  chunksError.value = ''
  try {
    const result = await api<{ items: Chunk[] }>(`/admin/kb/articles/${item.id}/versions/${version.id}/chunks`)
    chunks.value = result.items
  } catch (reason) { chunksError.value = messageFor(reason) }
  finally { chunksLoading.value = false }
}

const debugGroups = computed(() => {
  const data = debugResult.value
  if (!data) return []
  return [
    { key: 'bm25', label: 'BM25 关键词', rows: data.meta.candidates.bm25 },
    { key: 'vector', label: '向量语义', rows: data.meta.candidates.vector },
    { key: 'rrf', label: 'RRF 融合', rows: data.meta.candidates.rrf },
    { key: 'rerank', label: 'Reranker 精排', rows: data.meta.candidates.rerank },
  ]
})

function pick(version: Version | 'new') {
  const source = version === 'new' ? versions.value[0] : version
  current.value = version
  Object.assign(versionForm, { title: source?.title ?? '', body: source?.body ?? '', aliases: source?.aliases.join('、') ?? '',
    category: source?.category ?? '', hours: source?.return_rule?.window_hours_after_delivery ?? 168 })
  dirty.value = false
  chunks.value = []
  chunksError.value = ''
}

async function open(item: Article | 'new', prefer?: string) {
  const generation = ++openRequest
  article.value = item
  actionError.value = ''
  current.value = null
  versions.value = []
  if (item === 'new') {
    Object.assign(articleForm, { article_key: '', topic: 'general' })
    loadingVersions.value = false
    return
  }
  loadingVersions.value = true
  try {
    const history = await api<{ items: Version[] }>(`/admin/kb/articles/${item.id}/versions`)
    if (generation !== openRequest) return
    versions.value = history.items
    pick(history.items.find(version => version.id === prefer) ?? history.items[0] ?? 'new')
  } catch (reason) { if (generation === openRequest) actionError.value = messageFor(reason) }
  finally { if (generation === openRequest) loadingVersions.value = false }
}

async function create() {
  if (saving.value) return
  saving.value = true
  actionError.value = ''
  try {
    const item = await write<Article>('/admin/kb/articles', 'POST', articleForm)
    await open(item)
    await listing.load()
    saved.value = '条目已创建，可以填写首个版本。'
  } catch (reason) { actionError.value = messageFor(reason) }
  finally { saving.value = false }
}

async function commit(publish = false) {
  const item = article.value
  const version = current.value
  if (!item || item === 'new' || !version || saving.value || (publish && (version === 'new' || dirty.value))) return
  if (publish && !await askConfirm({title:'发布政策版本？',detail:'《' + versionForm.title + '》生效后将对顾客可见。',action:'确认发布'})) return
  saving.value = true
  actionError.value = ''
  try {
    const path = `/admin/kb/articles/${item.id}/versions`
    let updated: Version
    if (publish && version !== 'new') {
      updated = await write<Version>(`${path}/${version.id}/publish`, 'POST')
    } else {
      const values = { title: versionForm.title, body: versionForm.body,
        aliases: versionForm.aliases.split(/[、，,\n]/).map(term => term.trim()).filter(Boolean), category: versionForm.category.trim() || null,
        return_rule: item.article_key === 'return-policy' || (item.topic === 'return' && versionForm.category.trim())
          ? { eligible_order_statuses: ['delivered'], window_hours_after_delivery: versionForm.hours } : null }
      updated = await write<Version>(version === 'new' ? path : `${path}/${version.id}`, version === 'new' ? 'POST' : 'PATCH', values)
    }
    await open(item, updated.id)
    await listing.load()
    saved.value = publish ? `v${updated.version_no} 已发布。` : `v${updated.version_no} 草稿已保存。`
  } catch (reason) { actionError.value = messageFor(reason) }
  finally { saving.value = false }
}

function close() { openRequest++; article.value = null }
</script>

<template>
  <header class="page-heading"><div><h1>知识库</h1><p>维护版本化政策、批量导入文档，并调试混合检索效果。</p></div><button v-if="tab === 'articles'" :disabled="saving" @click="open('new')">＋ 新建条目</button></header>
  <nav class="kb-tabs" aria-label="知识库功能">
    <button class="button-secondary" :class="{ selected: tab === 'articles' }" @click="switchTab('articles')">条目与版本</button>
    <button class="button-secondary" :class="{ selected: tab === 'import' }" @click="switchTab('import')">文档导入</button>
    <button class="button-secondary" :class="{ selected: tab === 'debug' }" @click="switchTab('debug')">检索调试</button>
    <button class="button-secondary" :class="{ selected: tab === 'insights' }" @click="switchTab('insights')">质量数据</button>
  </nav>
  <p v-if="saved && tab === 'articles'" class="notice" role="status">{{ saved }}</p>
  <div v-if="tab === 'articles'" class="workspace-grid" :class="{ 'has-editor': article }">
    <section class="panel" aria-label="知识库条目">
      <form class="table-tools" @submit.prevent="listing.search"><label class="search"><span class="sr-only">搜索知识条目</span><input v-model="filters.q" placeholder="搜索标题或条目编号" /></label><label><span class="sr-only">主题</span><select v-model="filters.topic" @change="listing.search"><option value="">全部主题</option><option v-for="topic in topics" :key="topic" :value="topic">{{ labels[topic] }}</option></select></label><button class="button-secondary">搜索</button></form>
      <p v-if="error" class="error panel-body" role="alert">{{ error }} <button class="button-secondary" :disabled="busy" @click="listing.load()">重试</button></p>
      <LoadingShape v-else-if="busy" kind="rows" label="正在加载知识条目…" />
      <EmptyResult v-else-if="!items.length" text="暂无匹配条目。" :reset="Object.values(filters).some(Boolean)" @reset="listing.reset" />
      <div v-else class="table-scroll"><table class="responsive-records"><thead><tr><th>条目</th><th>主题</th><th>当前发布</th><th><span class="sr-only">操作</span></th></tr></thead><tbody>
        <tr v-for="item in items" :key="item.id"><td data-label="条目"><strong>{{ item.title || item.article_key }}</strong><small>{{ item.article_key }}</small></td><td data-label="主题">{{ labels[item.topic] }}</td><td data-label="当前发布"><span class="status" :data-state="item.live_version_no ? 'active' : 'inactive'">{{ item.live_version_no ? `v${item.live_version_no} 生效` : item.latest_status === 'published' ? '已过期' : '待发布' }}</span></td><td data-label="操作"><button class="button-text" :disabled="saving" :aria-label="`管理 ${item.article_key}`" @click="open(item)">管理</button></td></tr>
      </tbody></table></div>
      <div class="table-footer"><span>本页 {{ items.length }} 条</span><div v-if="trail.length > 1 || nextCursor"><button class="button-secondary" :disabled="trail.length < 2 || busy" @click="listing.previous">上一页</button> <button class="button-secondary" :disabled="!nextCursor || busy" @click="listing.next">下一页</button></div></div>
    </section>
    <section v-if="article" class="panel editor" aria-label="知识条目编辑">
      <div class="panel-heading"><div><h2>{{ article === 'new' ? '新建条目' : (article.title || article.article_key) }}</h2><small v-if="article !== 'new'">{{ labels[article.topic] }} · {{ article.article_key }}</small></div><button class="button-text" :disabled="saving" @click="close">关闭</button></div>
      <p v-if="actionError" class="error panel-body" role="alert">{{ actionError }}</p>
      <form v-if="article === 'new'" class="panel-body editor-form" @submit.prevent="create">
        <label>条目编号<input v-model="articleForm.article_key" pattern="[a-z0-9][a-z0-9\-]{0,79}" placeholder="如 delivery-times" required /></label>
        <label>内容主题<select v-model="articleForm.topic"><option v-for="topic in topics" :key="topic" :value="topic">{{ labels[topic] }}</option></select></label>
        <button :disabled="saving">创建条目</button>
      </form>
      <LoadingShape v-else-if="loadingVersions" kind="rows" label="正在加载版本…" />
      <template v-else-if="current">
        <div class="panel-body version-strip"><span>历史版本</span><div class="actions">
          <button v-for="version in versions" :key="version.id" class="button-secondary" :class="{ selected: current !== 'new' && current.id === version.id }" :disabled="saving" @click="pick(version)">v{{ version.version_no }} · {{ version.status === 'draft' ? '草稿' : version.effective_to ? '历史' : '生效' }}</button>
          <button class="button-text" :disabled="saving" @click="pick('new')">＋ 新版本</button>
        </div></div>
        <div v-if="current !== 'new'" class="panel-body">
          <div class="split-line"><span class="eyebrow">分段与向量</span><button class="button-text" :disabled="chunksLoading" @click="loadChunks">{{ chunksLoading ? '加载中…' : chunks.length ? '刷新分段' : '查看分段' }}</button></div>
          <p v-if="chunksError" class="error" role="alert">{{ chunksError }}</p>
          <div v-if="chunks.length" class="kb-preview">
            <div v-for="chunk in chunks" :key="chunk.chunk_no" class="kb-chunk">
              <small>#{{ chunk.chunk_no }}<template v-if="chunk.heading"> · {{ chunk.heading }}</template> · {{ chunk.chars }} 字 · {{ chunk.embedded ? '已生成向量' : '未生成向量' }}</small>
              <p class="document-text">{{ chunk.body }}</p>
            </div>
          </div>
        </div>
        <div v-if="current !== 'new' && current.status === 'published'" class="panel-body detail-sheet">
          <p><strong>{{ current.title }}</strong></p><p class="document-text">{{ current.body }}</p>
          <dl><dt>生效时间</dt><dd>{{ dateTime(current.effective_from) }}</dd><dt>结束时间</dt><dd>{{ current.effective_to ? dateTime(current.effective_to) : '持续生效' }}</dd><dt>适用范围</dt><dd>{{ current.category || '全店商品' }}</dd><dt v-if="current.return_rule">申请窗口</dt><dd v-if="current.return_rule">签收后 {{ current.return_rule.window_hours_after_delivery }} 小时</dd></dl>
        </div>
        <form v-else class="panel-body editor-form" @input="dirty = true" @submit.prevent="commit()">
          <label>标题<input v-model="versionForm.title" maxlength="160" required /></label>
          <label>正文<textarea v-model="versionForm.body" maxlength="50000" rows="10" required /></label>
          <label>检索别名<input v-model="versionForm.aliases" placeholder="用逗号分隔" /></label>
          <label v-if="article.article_key !== 'return-policy'">限定品类<input v-model="versionForm.category" maxlength="64" placeholder="留空适用于全店" /></label>
          <label v-if="article.article_key === 'return-policy' || (article.topic === 'return' && versionForm.category.trim())">签收后申请窗口（小时）<input v-model.number="versionForm.hours" type="number" min="1" max="8760" required /></label>
          <div class="actions"><button :disabled="saving">保存草稿</button><button v-if="current !== 'new'" class="button-secondary" type="button" :disabled="saving || dirty" @click="commit(true)">发布版本</button></div>
        </form>
      </template>
    </section>
  </div>

  <section v-else-if="tab === 'import'" class="panel" aria-label="文档导入">
    <header class="panel-heading"><div><h2>批量导入文档</h2><small>支持 TXT、Markdown、PDF、DOCX；单文件不超过 10 MB，每次最多 10 份，导入后保存为草稿。</small></div></header>
    <p v-if="importError" class="error panel-body" role="alert">{{ importError }}</p>
    <p v-if="importMessage" class="notice panel-body" role="status">{{ importMessage }}</p>
    <form class="panel-body editor-form" @submit.prevent="previewDocuments">
      <div class="fields-row">
        <label>知识主题<select v-model="importForm.topic"><option v-for="topic in topics" :key="topic" :value="topic">{{ labels[topic] }}</option></select></label>
        <label>限定品类（可选）<input v-model="importForm.category" maxlength="64" placeholder="留空适用于全店" /></label>
      </div>
      <label>选择文档<input type="file" multiple accept=".txt,.md,.pdf,.docx" @change="chooseFiles" /></label>
      <div class="actions">
        <button :disabled="previewing || !importFiles.length">{{ previewing ? '解析中…' : '解析预览' }}</button>
        <button type="button" class="button-secondary" :disabled="importing || !importFiles.length" @click="importDocuments">{{ importing ? '导入中…' : '批量导入' }}</button>
        <small v-if="importFiles.length">已选择 {{ importFiles.length }} 个文件</small>
      </div>
    </form>
    <div v-if="previewErrors.length" class="panel-body">
      <p v-for="item in previewErrors" :key="item.file" class="error" role="alert">{{ item.file }}：{{ item.message }}</p>
    </div>
    <div v-if="previewItems.length" class="panel-body kb-preview">
      <article v-for="item in previewItems" :key="item.file" class="kb-preview-doc">
        <div class="split-line"><strong>{{ item.file }}</strong><small>{{ item.chars }} 字 · {{ item.chunks }} 段</small></div>
        <div v-for="chunk in item.preview" :key="chunk.chunk_no" class="kb-chunk">
          <small>#{{ chunk.chunk_no }}<template v-if="chunk.heading"> · {{ chunk.heading }}</template> · {{ chunk.chars }} 字</small>
          <p class="document-text">{{ chunk.body }}</p>
        </div>
      </article>
    </div>
  </section>

  <section v-else-if="tab === 'debug'" class="panel" aria-label="检索调试">
    <header class="panel-heading">
      <div><h2>检索效果调试</h2><small>观察 Query Rewrite、BM25、向量、RRF、Reranker 和证据判断。</small></div>
      <div v-if="debugResult" class="actions">
        <span class="status" :data-state="debugResult.status.embedding_available ? 'active' : 'inactive'">向量{{ debugResult.status.embedding_available ? '就绪' : '未就绪' }}</span>
        <span class="status" :data-state="debugResult.status.reranker_available ? 'active' : 'inactive'">精排{{ debugResult.status.reranker_available ? '就绪' : '未就绪' }}</span>
      </div>
    </header>
    <form class="panel-body table-tools" @submit.prevent="runDebug">
      <label class="search"><span class="sr-only">调试问题</span><input v-model="debugQuery" placeholder="输入顾客问题，如：签收后还能退货吗" /></label>
      <label><span class="sr-only">知识主题</span><select v-model="debugTopic"><option value="">全部主题</option><option v-for="topic in topics" :key="topic" :value="topic">{{ labels[topic] }}</option></select></label>
      <label><span class="sr-only">品类</span><input v-model="debugCategory" maxlength="64" placeholder="品类（可选）" /></label>
      <button :disabled="debugging || !debugQuery.trim()">{{ debugging ? '检索中…' : '开始检索' }}</button>
    </form>
    <p v-if="debugError" class="error panel-body" role="alert">{{ debugError }}</p>
    <template v-if="debugResult">
      <div class="kb-metrics">
        <div class="kb-metric"><small>检索模式</small><strong>{{ debugResult.meta.mode === 'hybrid' ? '混合检索' : '关键词' }}</strong></div>
        <div class="kb-metric"><small>证据判断</small><strong>{{ debugResult.meta.decision === 'answered' ? '有依据回答' : '证据不足' }}</strong></div>
        <div class="kb-metric"><small>总耗时</small><strong>{{ debugResult.meta.timings.total_ms ?? 0 }} ms</strong></div>
        <div class="kb-metric"><small>BM25 / 向量 / 精排</small><strong>{{ debugResult.meta.timings.bm25_ms ?? 0 }} / {{ debugResult.meta.timings.vector_ms ?? 0 }} / {{ debugResult.meta.timings.rerank_ms ?? 0 }} ms</strong></div>
      </div>
      <div class="panel-body detail-sheet">
        <p><strong>检索查询</strong></p>
        <p class="document-text">{{ debugResult.meta.rewritten_query }}</p>
        <small>主题：{{ debugResult.meta.filters.topics.join('、') || '全部' }} · 品类：{{ debugResult.meta.filters.category || '全店' }} · 命中 {{ debugResult.items.length }} 条</small>
      </div>
      <div class="panel-body kb-columns">
        <section v-for="group in debugGroups" :key="group.key" class="kb-candidate">
          <h3>{{ group.label }}</h3>
          <p v-if="!group.rows.length" class="muted">无候选</p>
          <article v-for="row in group.rows" :key="`${group.key}-${row.article_key}-${row.heading}`">
            <div class="split-line"><strong>{{ row.title }}</strong><small>v{{ row.version_no }} · {{ row.score.toFixed(3) }}</small></div>
            <small v-if="row.heading">{{ row.heading }}</small>
            <p class="document-text">{{ row.body }}</p>
          </article>
        </section>
      </div>
      <div v-if="debugResult.items.length" class="panel-body kb-preview">
        <h3>最终证据</h3>
        <article v-for="item in debugResult.items" :key="item.article_key" class="kb-chunk">
          <div class="split-line"><strong>{{ item.title }}（v{{ item.version_no }}）</strong><small>{{ item.score.toFixed(3) }}</small></div>
          <p class="document-text">{{ item.body }}</p>
        </article>
      </div>
    </template>
  </section>

  <section v-else class="panel" aria-label="知识质量数据">
    <header class="panel-heading"><div><h2>知识质量</h2><small>近 30 天检索命中、有据回答与失效提醒。</small></div><button class="button-secondary" :disabled="insightsBusy" @click="loadInsights">{{ insightsBusy ? '刷新中…' : '刷新' }}</button></header>
    <p v-if="insightsError" class="error panel-body" role="alert">{{ insightsError }}</p>
    <template v-if="insights">
      <div class="kb-metrics">
        <div class="kb-metric"><small>检索次数</small><strong>{{ insights.queries }}</strong></div>
        <div class="kb-metric"><small>知识命中率</small><strong>{{ percent(insights.hit_rate) }}</strong></div>
        <div class="kb-metric"><small>有据回答率</small><strong>{{ percent(insights.resolution_rate) }}</strong></div>
        <div class="kb-metric"><small>平均检索耗时</small><strong>{{ insights.average_latency_ms }} ms</strong></div>
      </div>
      <div class="panel-body detail-sheet">
        <p><strong>向量与精排</strong> · 向量：{{ insights.status.embedding_available ? 'BGE-M3 就绪' : '未就绪' }} · 精排：{{ insights.status.reranker_available ? 'BGE-Reranker 就绪' : '未就绪' }} · 分块向量 {{ insights.chunks.embedded }}/{{ insights.chunks.total }}</p>
      </div>
      <div class="panel-body kb-columns">
        <section class="kb-candidate">
          <h3>未命中问题</h3>
          <p v-if="!insights.misses.length" class="muted">暂无</p>
          <ul class="kb-list"><li v-for="item in insights.misses" :key="item.query"><span>{{ item.query }}</span><strong>{{ item.count }}</strong></li></ul>
        </section>
        <section class="kb-candidate">
          <h3>失效知识提醒</h3>
          <p v-if="!insights.stale.length" class="muted">暂无</p>
          <article v-for="item in insights.stale" :key="item.article_key">
            <div class="split-line"><strong>{{ item.title || item.article_key }}</strong><small>{{ item.days_old !== null ? `${item.days_old} 天` : '未发布' }}</small></div>
            <small>{{ item.reasons.join(' · ') }}<template v-if="item.last_hit_at"> · 最近命中 {{ dateTime(item.last_hit_at) }}</template></small>
          </article>
        </section>
      </div>
    </template>
  </section>
</template>
