<script setup lang="ts">
import EmptyResult from '../components/EmptyResult.vue'
import LoadingShape from '../components/LoadingShape.vue'
import { computed, nextTick, onUnmounted, onMounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { api } from '../api'
import ProductCard from '../components/ProductCard.vue'
import { vGlassTrack } from '../glass/track'
import type { CategoryCount, StorePage, StoreProduct } from '../store'
import { messageFor } from '../workspace'

const route = useRoute()
const router = useRouter()
const items = ref<StoreProduct[]>([])
const categories = ref<CategoryCount[]>([])
const total = ref(0)
const offset = ref(0)
const hasMore = ref(false)
const loading = ref(false)
const error = ref('')
const retryable = ref(false)
const q = ref('')
const category = ref('')
const sort = ref('recommended')
const minPrice = ref('')
const maxPrice = ref('')
const PAGE = 24
const sortOptions = [
  { value: 'recommended', label: '综合排序' },
  { value: 'sales', label: '销量优先' },
  { value: 'new', label: '最新上架' },
  { value: 'price_asc', label: '价格从低到高' },
  { value: 'price_desc', label: '价格从高到低' },
]
const subtitle = computed(() => {
  const parts = [category.value || '全部商品', `共 ${total.value} 件`]
  if (q.value) parts.unshift(`搜索「${q.value}」`)
  return parts.join(' · ')
})
let generation = 0
onUnmounted(() => { generation++ })

onMounted(async () => {
  try {
    categories.value = (await api<{ items: CategoryCount[] }>('/store/categories')).items
  } catch (reason) {
    error.value = messageFor(reason)
  }
})

watch(() => route.query, syncFromRoute, { immediate: true, deep: true })

function queryValue(name: string) {
  const value = route.query[name]
  return typeof value === 'string' ? value : ''
}

function syncFromRoute() {
  q.value = queryValue('q')
  category.value = queryValue('category')
  const requested = queryValue('sort')
  sort.value = sortOptions.some(option => option.value === requested) ? requested : 'recommended'
  minPrice.value = queryValue('min_price_cents') ? String(Number(queryValue('min_price_cents')) / 100) : ''
  maxPrice.value = queryValue('max_price_cents') ? String(Number(queryValue('max_price_cents')) / 100) : ''
  void load(true)
}

async function load(reset: boolean) {
  retryable.value = false
  const current = ++generation
  loading.value = true
  error.value = ''
  if (reset) {
    items.value = []
    offset.value = 0
    total.value = 0
  }
  const params = new URLSearchParams({ limit: String(PAGE), offset: String(reset ? 0 : offset.value) })
  if (q.value) params.set('q', q.value)
  if (category.value) params.set('category', category.value)
  if (sort.value !== 'recommended') params.set('sort', sort.value)
  const min = Number(minPrice.value)
  const max = Number(maxPrice.value)
  if (minPrice.value && Number.isFinite(min) && min >= 0) params.set('min_price_cents', String(Math.round(min * 100)))
  if (maxPrice.value && Number.isFinite(max) && max >= 0) params.set('max_price_cents', String(Math.round(max * 100)))
  try {
    const saved = window.history.state?.catalog
    const backPosition = reset && saved?.path === route.fullPath ? window.history.state?.scroll?.top : 0
    const target = reset && saved?.path === route.fullPath ? Number(saved.count) || PAGE : PAGE
    const page = await api<StorePage>(`/store/products?${params}`)
    while (current === generation && reset && page.has_more && page.next_offset != null && page.items.length < target) {
      params.set('offset',String(page.next_offset))
      const more = await api<StorePage>(`/store/products?${params}`)
      if (!more.items.length) break
      page.items.push(...more.items)
      page.next_offset = more.next_offset
      page.has_more = more.has_more
    }
    if (current !== generation) return
    items.value = reset ? page.items : [...items.value, ...page.items]
    total.value = page.total
    offset.value = page.next_offset ?? offset.value + page.items.length
    hasMore.value = page.has_more
    const catalog = { path:route.fullPath, count:items.value.length }
    window.history.replaceState({...window.history.state,catalog},'')
    if (backPosition > 0) {
      await nextTick()
      if (current === generation) window.scrollTo({top:backPosition, behavior:'instant'})
    }
  } catch (reason) {
    if (current === generation) { error.value = messageFor(reason); retryable.value = true }
  } finally {
    if (current === generation) loading.value = false
  }
}

function pushQuery(patch: Record<string, string | undefined>) {
  const query: Record<string, string> = {}
  for (const [key, value] of Object.entries({ ...route.query, ...patch })) {
    if (typeof value === 'string' && value) query[key] = value
  }
  void router.replace({ path: '/products', query })
}

function submitSearch() {
  pushQuery({ q: q.value.trim() || undefined })
}

function chooseCategory(value: string) {
  pushQuery({ category: value || undefined })
}

function chooseSort(value: string) {
  sort.value = value
  pushQuery({ sort: value === 'recommended' ? undefined : value })
}

function applyPrice() {
  retryable.value = false
  const min = minPrice.value ? Math.round(Number(minPrice.value) * 100) : undefined
  const max = maxPrice.value ? Math.round(Number(maxPrice.value) * 100) : undefined
  if ((min !== undefined && (!Number.isFinite(min) || min < 0)) || (max !== undefined && (!Number.isFinite(max) || max < 0))) {
    error.value = '请输入有效的价格区间。'
    return
  }
  if (min != null && max != null && min > max) {
    error.value = '最低价不能高于最高价。'
    return
  }
  error.value = ''
  pushQuery({
    min_price_cents: min === undefined ? undefined : String(min),
    max_price_cents: max === undefined ? undefined : String(max),
  })
}

function resetFilters() {
  if (route.fullPath === '/products') syncFromRoute()
  else void router.replace('/products')
}

function loadMore() {
  if (!loading.value) void load(false)
}
</script>

<template>
  <header class="page-heading store-page-heading">
    <div>
      <p class="eyebrow">商品目录</p>
      <h1>挑选一件喜欢的</h1>
      <p>{{ subtitle }} · 价格及销量仅供演示</p>
    </div>
    <button class="button-text" type="button" @click="resetFilters">重置筛选</button>
  </header>

  <section class="panel store-filter-panel">
    <form class="store-search-row" @submit.prevent="submitSearch">
      <label class="search"><span class="sr-only">搜索商品</span><input v-model="q" placeholder="搜索商品名称、SKU 或品类" /></label>
      <button class="button-secondary">搜索</button>
    </form>
    <div class="store-filter-row">
      <div v-glass-track class="filter-chips glass-track" aria-label="商品品类">
        <button type="button" :class="{ selected: !category }" @click="chooseCategory('')">全部</button>
        <button v-for="item in categories" :key="item.category" type="button"
          :class="{ selected: category === item.category }" @click="chooseCategory(item.category)">
          {{ item.category }}<small>{{ item.count }}</small>
        </button>
      </div>
      <div class="price-filter">
        <label><span class="sr-only">最低价</span><input v-model="minPrice" type="number" min="0" placeholder="最低价" /></label>
        <span aria-hidden="true">—</span>
        <label><span class="sr-only">最高价</span><input v-model="maxPrice" type="number" min="0" placeholder="最高价" /></label>
        <button class="button-secondary" type="button" @click="applyPrice">确定</button>
      </div>
      <label class="sort-select"><span class="sr-only">排序</span>
        <select v-model="sort" @change="chooseSort(sort)">
          <option v-for="option in sortOptions" :key="option.value" :value="option.value">{{ option.label }}</option>
        </select>
      </label>
    </div>
  </section>

  <p v-if="error" class="error" role="alert">{{ error }} <button v-if="retryable" class="button-secondary" :disabled="loading" @click="load(!items.length)">重试</button></p>
  <LoadingShape v-if="loading && !items.length" kind="catalog" label="正在加载商品…" />
  <EmptyResult v-else-if="!items.length && !error" text="没有找到匹配的商品，试试调整筛选条件。" reset @reset="resetFilters" />
  <div v-else class="product-grid store-product-grid">
    <ProductCard v-for="product in items" :key="product.sku" :product="product" />
  </div>
  <div v-if="hasMore" class="store-more">
    <button class="button-secondary" :disabled="loading" @click="loadMore">{{ loading ? '加载中…' : '加载更多' }}</button>
  </div>
</template>

<style scoped>
@media (max-width: 680px) {
  .store-filter-panel .filter-chips {
    flex-wrap: nowrap;
    overflow-x: auto;
    max-width: 100%;
    min-width: 0;
  }
  .filter-chips button { flex: none; white-space: nowrap }
}
</style>
