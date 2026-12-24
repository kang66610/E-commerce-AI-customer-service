<script setup lang="ts">
import EmptyResult from '../components/EmptyResult.vue'
import LoadingShape from '../components/LoadingShape.vue'
import { ref, watch } from 'vue'
import { vGlassTrack } from '../glass/track'
import { dateTime, labels, useListing } from '../workspace'

type Entry = { article_key: string; topic: string; title: string; body: string; version_no: number; effective_from: string; category: string | null }
const listing = useListing<Entry>('/customer/faq', { q: '', topic: '', category: '' })
const { filters, items, busy, error, nextCursor, trail } = listing
const selected = ref<Entry | null>(null)
watch(items, (rows) => { selected.value = rows.find(item => item.article_key === selected.value?.article_key) ?? rows[0] ?? null })
</script>

<template>
  <header class="page-heading"><div><h1>帮助中心</h1><p>查找配送、优惠、售后与账户问题的答案。</p></div></header>
  <section class="panel help-panel" :aria-busy="busy">
    <form class="table-tools" @submit.prevent="listing.search">
      <label class="search"><span class="sr-only">搜索帮助</span><input v-model="filters.q" placeholder="搜索，如退货、优惠、物流" /></label>
      <label><span class="sr-only">帮助主题</span><select v-model="filters.topic" @change="listing.search"><option value="">全部主题</option><option v-for="topic in ['return', 'promotion', 'delivery', 'account', 'general']" :key="topic" :value="topic">{{ labels[topic] }}</option></select></label>
      <label><span class="sr-only">商品品类</span><input v-model="filters.category" placeholder="品类（可选）" /></label><button class="button-secondary">搜索</button>
    </form>
    <p v-if="error" class="error panel-body" role="alert">{{ error }} <button class="button-secondary" :disabled="busy" @click="listing.load()">重试</button></p>
    <LoadingShape v-else-if="busy" kind="rows" label="正在加载帮助内容…" />
    <EmptyResult v-else-if="!items.length" text="暂无匹配帮助内容。" :reset="Object.values(filters).some(Boolean)" @reset="listing.reset" />
    <div v-else class="help-layout">
      <div v-glass-track class="help-index glass-track" aria-label="帮助条目"><button v-for="item in items" :key="item.article_key" :class="{ selected: selected?.article_key === item.article_key }" @click="selected = item"><small>{{ labels[item.topic] }}</small><strong>{{ item.title }}</strong></button></div>
      <article v-if="selected" class="help-article"><h2>{{ selected.title }}</h2><p class="muted">v{{ selected.version_no }} · 生效于 {{ dateTime(selected.effective_from) }}</p><p class="document-text">{{ selected.body }}</p></article>
    </div>
    <div v-if="trail.length > 1 || nextCursor" class="table-footer"><button class="button-secondary" :disabled="trail.length < 2 || busy" @click="listing.previous">上一页</button><button class="button-secondary" :disabled="!nextCursor || busy" @click="listing.next">下一页</button></div>
  </section>
</template>
