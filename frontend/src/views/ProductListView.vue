<script setup lang="ts">
import EmptyResult from '../components/EmptyResult.vue'
import LoadingShape from '../components/LoadingShape.vue'
import { computed, nextTick, onUnmounted, onMounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { PhX } from '@phosphor-icons/vue'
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
const activeFilters = computed(() => {
  const tags: { key: string; label: string; remove: () => void }[] = []
  if (q.value) {
    tags.push({ key: 'q', label: `关键词：${q.value}`, remove: () => pushQuery({ q: undefined }) })
  }
  if (category.value) {
    tags.push({ key: 'category', label: `品类：${category.value}`, remove: () => pushQuery({ category: undefined }) })
  }
  const hasMin = Boolean(queryValue('min_price_cents'))
  const hasMax = Boolean(queryValue('max_price_cents'))
  if (hasMin || hasMax) {
    const minText = hasMin ? `¥${Number(queryValue('min_price_cents')) / 100}` : ''
    const maxText = hasMax ? `¥${Number(queryValue('max_price_cents')) / 100}` : ''
    const text = hasMin && hasMax ? `${minText}–${maxText}` : hasMin ? `${minText} 以上` : `${maxText} 以内`
    tags.push({
      key: 'price',
      label: `价格：${text}`,
      remove: () => pushQuery({ min_price_cents: undefined, max_price_cents: undefined }),
    })
  }
  if (sort.value !== 'recommended') {
    const match = sortOptions.find(option => option.value === sort.value)
    if (match) tags.push({ key: 'sort', label: `排序：${match.label}`, remove: () => pushQuery({ sort: undefined }) })
  }
  return tags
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
    <div class="store-filter-row">
      <div v-glass-track class="filter-chips glass-track" aria-label="商品品类">
        <button type="button" :class="{ selected: !category }" @click="chooseCategory('')">全部</button>
        <button v-for="item in categories" :key="item.category" type="button"
          :class="{ selected: category === item.category }" @click="chooseCategory(item.category)">
          {{ item.category }}<small>{{ item.count }}</small>
        </button>
      </div>
      <div class="price-filter">
        <label><span class="sr-only">最低价</span><input v-model="minPrice" type="number" min="0" placeholder="最低价" @keydown.enter="applyPrice" /></label>
        <span aria-hidden="true">—</span>
        <label><span class="sr-only">最高价</span><input v-model="maxPrice" type="number" min="0" placeholder="最高价" @keydown.enter="applyPrice" /></label>
        <button class="button-secondary" type="button" @click="applyPrice">确定</button>
      </div>
      <label class="sort-select"><span class="sr-only">排序</span>
        <select v-model="sort" @change="chooseSort(sort)">
          <option v-for="option in sortOptions" :key="option.value" :value="option.value">{{ option.label }}</option>
        </select>
      </label>
    </div>
    <div v-if="activeFilters.length" class="active-filters" aria-label="已选筛选条件">
      <span class="active-filters-label">已选：</span>
      <button v-for="tag in activeFilters" :key="tag.key" type="button" class="filter-tag"
        :aria-label="`移除筛选 ${tag.label}`" @click="tag.remove()">
        {{ tag.label }}<PhX :size="12" weight="bold" aria-hidden="true" />
      </button>
      <button v-if="activeFilters.length > 1" type="button" class="button-text active-filters-clear" @click="resetFilters">清空全部</button>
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
.active-filters {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: .4rem;
  padding: .65rem 1.1rem;
  border-top: 1px solid var(--line);
  background: var(--surface-panel);
  font-size: .78rem;
}
.active-filters-label { color: var(--muted-soft); font-weight: 500; }
.filter-tag {
  min-height: 1.75rem;
  padding: .15rem .55rem .15rem .7rem;
  gap: .3rem;
  border-radius: 99rem;
  border: 1px solid var(--tint-border);
  background: var(--tint);
  color: var(--brand-deep);
  box-shadow: none;
  font-size: .76rem;
  font-weight: 550;
}
.filter-tag:hover {
  background: var(--tint-strong);
  border-color: var(--brand);
  box-shadow: none;
}
.active-filters-clear { min-height: 1.75rem; padding: .15rem .45rem; font-size: .76rem; }
@media (max-width: 680px) {
  .store-filter-panel .filter-chips {
    flex-wrap: nowrap;
    overflow-x: auto;
    max-width: 100%;
    min-width: 0;
  }
  .filter-chips button { flex: none; white-space: nowrap; }
  .active-filters { padding-inline: .85rem; }
}
</style>
