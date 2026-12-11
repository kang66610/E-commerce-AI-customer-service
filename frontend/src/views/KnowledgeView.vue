<script setup lang="ts">
import { reactive, ref } from 'vue'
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
const confirmation = ref(false)
const dirty = ref(false)
const saved = ref('')
const actionError = ref('')
const articleForm = reactive({ article_key: '', topic: 'general' })
const versionForm = reactive({ title: '', body: '', aliases: '', category: '', hours: 168 })
let openRequest = 0

function pick(version: Version | 'new') {
  const source = version === 'new' ? versions.value[0] : version
  current.value = version
  Object.assign(versionForm, { title: source?.title ?? '', body: source?.body ?? '', aliases: source?.aliases.join('、') ?? '',
    category: source?.category ?? '', hours: source?.return_rule?.window_hours_after_delivery ?? 168 })
  dirty.value = false
  confirmation.value = false
}

async function open(item: Article | 'new', prefer?: string) {
  const generation = ++openRequest
  article.value = item
  actionError.value = ''
  current.value = null
  versions.value = []
  confirmation.value = false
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
        return_rule: item.article_key === 'return-policy' ? { eligible_order_statuses: ['delivered'], window_hours_after_delivery: versionForm.hours } : null }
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
  <header class="page-heading"><div><h1>FAQ 与政策</h1><p>维护帮助内容、发布政策版本并查阅生效历史。</p></div><button :disabled="saving" @click="open('new')">＋ 新建条目</button></header>
  <p v-if="saved" class="notice" role="status">{{ saved }}</p>
  <div class="workspace-grid" :class="{ 'has-editor': article }">
    <section class="panel" aria-label="知识库条目">
      <form class="table-tools" @submit.prevent="listing.search"><label class="search"><span class="sr-only">搜索知识条目</span><input v-model="filters.q" placeholder="搜索标题或条目编号" /></label><label><span class="sr-only">主题</span><select v-model="filters.topic" @change="listing.search"><option value="">全部主题</option><option v-for="topic in topics" :key="topic" :value="topic">{{ labels[topic] }}</option></select></label><button class="button-secondary">搜索</button></form>
      <p v-if="error" class="error panel-body" role="alert">{{ error }}</p>
      <p v-else-if="busy" class="panel-body muted" role="status">正在加载知识条目…</p>
      <p v-else-if="!items.length" class="panel-body muted">暂无匹配条目。</p>
      <div v-else class="table-scroll"><table><thead><tr><th>条目</th><th>主题</th><th>当前发布</th><th><span class="sr-only">操作</span></th></tr></thead><tbody>
        <tr v-for="item in items" :key="item.id"><td><strong>{{ item.title || item.article_key }}</strong><small>{{ item.article_key }}</small></td><td>{{ labels[item.topic] }}</td><td><span class="status" :data-state="item.live_version_no ? 'active' : 'inactive'">{{ item.live_version_no ? `v${item.live_version_no} 生效` : item.latest_status === 'published' ? '已过期' : '待发布' }}</span></td><td><button class="button-text" :disabled="saving" :aria-label="`管理 ${item.article_key}`" @click="open(item)">管理</button></td></tr>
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
      <p v-else-if="loadingVersions" class="panel-body muted" role="status">正在加载版本…</p>
      <template v-else-if="current">
        <div class="panel-body version-strip"><span>历史版本</span><div class="actions">
          <button v-for="version in versions" :key="version.id" class="button-secondary" :class="{ selected: current !== 'new' && current.id === version.id }" :disabled="saving" @click="pick(version)">v{{ version.version_no }} · {{ version.status === 'draft' ? '草稿' : version.effective_to ? '历史' : '生效' }}</button>
          <button class="button-text" :disabled="saving" @click="pick('new')">＋ 新版本</button>
        </div></div>
        <div v-if="current !== 'new' && current.status === 'published'" class="panel-body detail-sheet">
          <p><strong>{{ current.title }}</strong></p><p class="document-text">{{ current.body }}</p>
          <dl><dt>生效时间</dt><dd>{{ dateTime(current.effective_from) }}</dd><dt>结束时间</dt><dd>{{ current.effective_to ? dateTime(current.effective_to) : '持续生效' }}</dd><dt>适用范围</dt><dd>{{ current.category || '全店商品' }}</dd><dt v-if="current.return_rule">申请窗口</dt><dd v-if="current.return_rule">签收后 {{ current.return_rule.window_hours_after_delivery }} 小时</dd></dl>
        </div>
        <form v-else class="panel-body editor-form" @input="dirty = true; confirmation = false" @submit.prevent="commit()">
          <label>标题<input v-model="versionForm.title" maxlength="160" required /></label>
          <label>正文<textarea v-model="versionForm.body" maxlength="8000" rows="6" required /></label>
          <label>检索别名<input v-model="versionForm.aliases" placeholder="用逗号分隔" /></label>
          <label v-if="article.article_key !== 'return-policy'">限定品类<input v-model="versionForm.category" maxlength="64" placeholder="留空适用于全店" /></label>
          <label v-else>签收后申请窗口（小时）<input v-model.number="versionForm.hours" type="number" min="1" max="8760" required /></label>
          <div class="actions"><button :disabled="saving">保存草稿</button><button v-if="current !== 'new' && !confirmation" class="button-secondary" type="button" :disabled="saving || dirty" @click="confirmation = true">发布版本</button></div>
          <div v-if="confirmation" class="publish-confirm"><p>发布后，顾客将看到这一版本。</p><div class="actions"><button type="button" :disabled="saving" @click="commit(true)">确认发布</button><button class="button-text" type="button" @click="confirmation = false">取消</button></div></div>
        </form>
      </template>
    </section>
  </div>
</template>
