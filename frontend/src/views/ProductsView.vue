<script setup lang="ts">
import { askConfirm } from '../experience'
import EmptyResult from '../components/EmptyResult.vue'
import LoadingShape from '../components/LoadingShape.vue'
import { computed, reactive, ref } from 'vue'
import { write } from '../session'
import { labels, messageFor, money, useListing, type Product } from '../workspace'

const props = defineProps<{ admin?: boolean }>()
const listing = useListing<Product>(props.admin ? '/admin/products' : '/customer/products', props.admin ? { q: '', status: '' } : { q: '' })
const { filters, items, busy, error, nextCursor, trail } = listing
const panel = ref<'new' | Product | null>(null)
const saving = ref(false)
const saved = ref('')
const formError = ref('')
const defaults = { sku: '', name: '', category: '', brand: '', price: 0, stock_qty: 0, status: 'active' }
const form = reactive({ ...defaults })
const attributeRows = ref<{ key: string; value: string }[]>([])
const title = computed(() => props.admin ? '商品管理' : '商品目录')

function edit(product: 'new' | Product) {
  saved.value = ''
  formError.value = ''
  panel.value = product
  Object.assign(form, product === 'new' ? defaults : { ...product, brand: product.brand ?? '', price: product.price_cents / 100 })
  attributeRows.value = product === 'new'
    ? []
    : Object.entries(product.attributes ?? {}).map(([key, value]) => ({ key, value }))
}

const attributesText = (product: Product) => Object.entries(product.attributes ?? {})
  .map(([key, value]) => `${key}:${value}`).join(' · ')

async function save() {
  const current = panel.value
  if (!current || saving.value) return
  if (current !== 'new' && current.status === 'active' && form.status === 'inactive' && !await askConfirm({
    title:'下架商品？',detail:current.name + ' 将从在售商品目录中移除。',action:'确认下架',danger:true
  })) return
  formError.value = ''
  saving.value = true
  const attributes = Object.fromEntries(attributeRows.value
    .map(row => [row.key.trim(), row.value.trim()] as const)
    .filter(([key, value]) => key && value))
  const values = { name: form.name, category: form.category, brand: form.brand.trim() || null,
    price_cents: Math.round(form.price * 100), stock_qty: form.stock_qty, status: form.status, attributes }
  try {
    if (current === 'new') await write('/admin/products', 'POST', { ...values, sku: form.sku })
    else await write(`/admin/products/${current.id}`, 'PATCH', values)
    panel.value = null
    saved.value = current === 'new' ? '商品已创建。' : '商品已更新。'
    await listing.load()
  } catch (reason) {
    formError.value = messageFor(reason)
  } finally {
    saving.value = false
  }
}
</script>

<template>
  <header class="page-heading">
    <div><h1>{{ title }}</h1><p>{{ admin ? '管理商品、价格、库存与 SKU 属性。' : '查找商品，查看当前价格与库存。' }}</p></div>
    <button v-if="admin" :disabled="saving" @click="edit('new')">＋ 新建商品</button>
  </header>
  <p v-if="saved" class="notice" role="status">{{ saved }}</p>
  <div class="workspace-grid" :class="{ 'has-editor': panel }">
    <section class="panel" aria-label="商品列表">
      <form class="table-tools" @submit.prevent="listing.search">
        <label class="search"><span class="sr-only">搜索商品</span><input v-model="filters.q" placeholder="搜索商品名称、SKU 或品类" /></label>
        <label v-if="admin"><span class="sr-only">商品状态</span><select v-model="filters.status" @change="listing.search"><option value="">全部状态</option><option value="active">在售</option><option value="inactive">已下架</option></select></label>
        <button class="button-secondary">搜索</button>
      </form>
      <p v-if="error" class="error panel-body" role="alert">{{ error }} <button class="button-secondary" :disabled="busy" @click="listing.load()">重试</button></p>
      <LoadingShape v-else-if="busy" kind="rows" label="正在加载商品…" />
      <EmptyResult v-else-if="!items.length" text="暂无匹配商品。" :reset="Object.values(filters).some(Boolean)" @reset="listing.reset" />
      <div v-else-if="admin" class="table-scroll"><table class="responsive-records">
        <thead><tr><th>商品</th><th>品类</th><th class="numeric">售价</th><th class="numeric">库存</th><th>状态</th><th><span class="sr-only">操作</span></th></tr></thead>
        <tbody><tr v-for="product in items" :key="product.sku">
          <td data-label="商品"><div class="cell-title"><span class="item-mark" aria-hidden="true">{{ product.category[0] }}</span><div><strong>{{ product.name }}</strong><small>{{ product.sku }}</small><small v-if="attributesText(product)" class="muted">{{ attributesText(product) }}</small></div></div></td>
          <td data-label="品类">{{ product.category }}</td><td data-label="售价" class="numeric">{{ money(product.price_cents) }}</td><td data-label="库存" class="numeric">{{ product.stock_qty }}</td>
          <td data-label="状态"><span class="status" :data-state="product.status">{{ labels[product.status] }}</span></td>
          <td data-label="操作"><button class="button-text" :disabled="saving" :aria-label="`编辑 ${product.name}`" @click="edit(product)">编辑</button></td>
        </tr></tbody>
      </table></div>
      <div v-else class="product-list"><article v-for="product in items" :key="product.sku">
        <span class="item-mark" aria-hidden="true">{{ product.category[0] }}</span><div><p class="muted">{{ product.category }}<template v-if="product.brand"> · {{ product.brand }}</template></p><h2>{{ product.name }}</h2><small>{{ product.sku }}</small></div><strong class="numeric">{{ money(product.price_cents) }}</strong>
      </article></div>
      <div class="table-footer"><span>本页 {{ items.length }} 条</span><div v-if="trail.length > 1 || nextCursor"><button class="button-secondary" :disabled="trail.length < 2 || busy" @click="listing.previous">上一页</button> <button class="button-secondary" :disabled="!nextCursor || busy" @click="listing.next">下一页</button></div></div>
    </section>
    <section v-if="panel" class="panel editor" aria-label="商品编辑">
      <div class="panel-heading"><h2>{{ panel === 'new' ? '新建商品' : '编辑商品' }}</h2><button class="button-text" :disabled="saving" @click="panel = null">关闭</button></div>
      <form class="panel-body editor-form" @submit.prevent="save">
        <label>SKU<input v-model="form.sku" maxlength="40" required :readonly="panel !== 'new'" /></label>
        <label>商品名称<input v-model="form.name" maxlength="150" required /></label>
        <div class="fields-row"><label>品类<input v-model="form.category" maxlength="64" required /></label><label>品牌<input v-model="form.brand" maxlength="80" /></label></div>
        <div class="fields-row"><label>售价（元）<input v-model.number="form.price" type="number" min="0" step="0.01" required /></label><label>库存<input v-model.number="form.stock_qty" type="number" min="0" required /></label></div>
        <label>上架状态<select v-model="form.status"><option value="active">在售</option><option value="inactive">已下架</option></select></label>
        <div class="attribute-editor">
          <p class="muted">SKU 属性</p>
          <div v-for="(row, index) in attributeRows" :key="index" class="fields-row">
            <label>属性名<input v-model="row.key" maxlength="20" placeholder="颜色" /></label>
            <label>属性值<input v-model="row.value" maxlength="40" placeholder="黑色" /></label>
            <button type="button" class="button-text" :disabled="saving" @click="attributeRows.splice(index, 1)">删除</button>
          </div>
          <button type="button" class="button-secondary" :disabled="saving" @click="attributeRows.push({ key: '', value: '' })">＋ 添加属性</button>
        </div>
        <p v-if="formError" class="error" role="alert">{{ formError }}</p>
        <button type="submit" :disabled="saving">{{ saving ? '正在保存…' : '保存商品' }}</button>
      </form>
    </section>
  </div>
</template>
