<script setup lang="ts">
import { askConfirm } from '../experience'
import EmptyResult from '../components/EmptyResult.vue'
import LoadingShape from '../components/LoadingShape.vue'
import { onMounted, ref } from 'vue'
import { api } from '../api'
import { write } from '../session'
import { dateTime, messageFor, money } from '../workspace'

const names = { budget_cents: '预算', usage: '用途', fit: '佩戴偏好', size: '尺码' }
type PreferenceKey = keyof typeof names
type Preference = {
  id: string; category: string; key: PreferenceKey; value: string | number; source: 'conversation' | 'customer'
  expires_at: string; confidence: number; expired: boolean
}
type Profile = { enabled: boolean; items: Preference[] }
const path = '/customer/preferences'
const profile = ref<Profile | null>(null)
const draft = ref<{ category: string; key: PreferenceKey; value: string } | null>(null)
const editing = ref(false)
const busy = ref(false)
const error = ref('')

async function refresh(operation?: () => Promise<unknown>) {
  busy.value = true
  error.value = ''
  try {
    await operation?.()
    profile.value = await api<Profile>(path)
  } catch (reason) {
    error.value = messageFor(reason)
  } finally {
    busy.value = false
  }
}

function open(row?: Preference) {
  editing.value = Boolean(row)
  draft.value = row ? {
    category: row.category, key: row.key,
    value: row.key === 'budget_cents' ? String(Number(row.value) / 100) : String(row.value),
  } : { category: '', key: 'budget_cents', value: '' }
}

async function save() {
  const entry = draft.value
  if (!entry) return
  const value = entry.key === 'budget_cents' ? Math.round(Number(entry.value) * 100) : entry.value.trim()
  await refresh(async () => {
    await write(path, 'PUT', { ...entry, value })
    draft.value = null
  })
}

async function remove(entry: Preference) {
  if (!await askConfirm({ title:'删除偏好？', detail:entry.category + ' · ' + names[entry.key] + ' 将不再用于推荐。', action:'确认删除',danger:true })) return
  await refresh(async () => { await write(path + '/' + entry.id, 'DELETE'); draft.value = null })
}

onMounted(() => refresh())
</script>

<template>
  <section aria-labelledby="preference-heading">
    <header class="page-heading">
      <div><h1 id="preference-heading">个性化偏好</h1><p>管理客服跨对话推荐时可使用的偏好。</p></div>
      <button type="button" :disabled="busy" @click="open()">添加偏好</button>
    </header>
    <p v-if="error" class="error" role="alert">{{ error }} <button v-if="!profile" class="button-secondary" :disabled="busy" @click="refresh()">重试</button></p>
    <section v-if="profile" class="panel panel-body preference-settings" aria-label="个性化设置">
      <strong>个性化推荐{{ profile.enabled ? '已开启' : '已关闭' }}</strong>
      <button type="button" class="button-secondary" :disabled="busy"
        @click="refresh(() => write(path + '/settings', 'PATCH', { enabled: !profile?.enabled }))">
        {{ profile.enabled ? '关闭个性化推荐' : '开启个性化推荐' }}
      </button>
    </section>
    <LoadingShape v-else-if="busy" kind="rows" label="正在读取偏好…" />

    <form v-if="draft" class="panel panel-body editor-form preference-form" @submit.prevent="save">
      <h2>{{ editing ? '编辑偏好' : '添加偏好' }}</h2>
      <label>商品品类<input v-model.trim="draft.category" maxlength="64" :readonly="editing" required /></label>
      <label>偏好类型<select v-model="draft.key" :disabled="editing" @change="draft.value = ''">
        <option v-for="(label, key) in names" :key="key" :value="key">{{ label }}</option>
      </select></label>
      <label v-if="draft.key === 'budget_cents'">预算（元）
        <input v-model="draft.value" type="number" min="0" max="1000000" step="0.01" required />
      </label>
      <label v-else-if="draft.key === 'usage'">用途
        <select v-model="draft.value" required><option value="" disabled>请选择</option><option v-for="name in ['运动', '通勤', '游戏', '办公']" :key="name">{{ name }}</option></select>
      </label>
      <label v-else-if="draft.key === 'fit'">佩戴偏好
        <select v-model="draft.value" required><option value="" disabled>请选择</option><option>轻便</option></select>
      </label>
      <label v-else>尺码<input v-model.trim="draft.value" maxlength="8" placeholder="例如 M、42 或 40mm" required /></label>
      <div class="actions">
        <button type="submit" :disabled="busy">保存偏好</button>
        <button type="button" class="button-text" :disabled="busy" @click="draft = null">取消</button>
      </div>
    </form>

    <div v-if="profile" class="panel preference-table">
      <EmptyResult v-if="!profile.items.length" text="暂无已保存的偏好。"><button class="button-secondary" @click="open()">设置第一条偏好</button></EmptyResult>
      <div v-else class="table-scroll"><table class="responsive-records">
        <thead><tr><th>品类</th><th>偏好</th><th>来源</th><th>有效期</th><th>操作</th></tr></thead>
        <tbody><tr v-for="entry in profile.items" :key="entry.id">
          <td data-label="品类">{{ entry.category }}</td><td data-label="偏好">{{ names[entry.key] }} · {{ entry.key === 'budget_cents' ? money(Number(entry.value)) : entry.value }}</td>
          <td data-label="来源">{{ entry.source === 'conversation' ? '你在对话中表达' : '你手动设置' }}<small>置信度 {{ entry.confidence }}%</small></td>
          <td data-label="有效期">{{ entry.expired ? '已过期' : dateTime(entry.expires_at) }}</td>
          <td data-label="操作"><div class="actions">
            <button type="button" class="button-text" :disabled="busy" @click="open(entry)">编辑</button>
            <button type="button" class="button-text" :disabled="busy"
              :aria-label="'删除' + entry.category + names[entry.key]"
              @click="remove(entry)">删除</button>
          </div></td>
        </tr></tbody>
      </table></div>
    </div>
  </section>
</template>

<style scoped>
.preference-settings { display: flex; justify-content: space-between; align-items: center; gap: .7rem; flex-wrap: wrap; }
.preference-form, .preference-table { margin-top: 1rem; }
.preference-form { max-width: 35rem; }
.preference-form h2 { font-size: 1rem; margin: 0; }
</style>
