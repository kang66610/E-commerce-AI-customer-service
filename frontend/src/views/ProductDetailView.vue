<script setup lang="ts">
import LoadingShape from '../components/LoadingShape.vue'
import { ref, watch } from 'vue'
import { useRoute } from 'vue-router'
import { api } from '../api'
import ProductArt from '../components/ProductArt.vue'
import ProductCard from '../components/ProductCard.vue'
import type { StoreProduct } from '../store'
import { messageFor, money } from '../workspace'

const route = useRoute()
const product = ref<StoreProduct | null>(null)
const related = ref<StoreProduct[]>([])
const loading = ref(true)
const error = ref('')

watch(() => route.params.sku, async (sku, _previous, onCleanup) => {
  let current = true
  onCleanup(() => { current = false })
  loading.value = true
  error.value = ''
  product.value = null
  related.value = []
  try {
    const data = await api<{ product: StoreProduct; related: StoreProduct[] }>(`/store/products/${encodeURIComponent(String(sku))}`)
    if (!current) return
    product.value = data.product
    related.value = data.related
  } catch (reason) {
    if (current) error.value = messageFor(reason)
  } finally {
    if (current) loading.value = false
  }
}, { immediate: true })
</script>

<template>
  <LoadingShape v-if="loading" kind="detail" label="正在加载商品…" />
  <p v-else-if="error" class="error" role="alert">{{ error }} <RouterLink class="button-text link-button" to="/products">返回商品目录</RouterLink></p>
  <template v-else-if="product">
    <nav class="store-breadcrumb" aria-label="面包屑">
      <RouterLink to="/">首页</RouterLink><span aria-hidden="true">/</span>
      <RouterLink to="/products">商品目录</RouterLink><span aria-hidden="true">/</span>
      <RouterLink :to="{ path: '/products', query: { category: product.category } }">{{ product.category }}</RouterLink>
      <span aria-hidden="true">/</span><span>{{ product.name }}</span>
    </nav>

    <section class="product-detail">
      <div class="product-detail-art">
        <ProductArt :sku="product.sku" :color="product.attributes.颜色" :category="product.category" :name="product.name" large />
      </div>
      <div class="product-detail-info">
        <p class="eyebrow">{{ product.category }} · {{ product.brand || '千姬' }}</p>
        <h1>{{ product.name }}</h1>
        <p class="product-detail-sku mono">{{ product.sku }}</p>
        <div class="product-price-line">
          <strong class="numeric">{{ money(product.price_cents) }}</strong>
          <span class="status" :data-state="product.in_stock ? 'active' : 'exception'">{{ product.in_stock ? `现货 · 库存 ${product.stock_qty}` : '暂时缺货' }}</span>
        </div>

        <p>{{ product.description }}</p>
        <small class="muted">商品图为演示素材，具体款式以规格为准。</small>
        <p v-if="product.sold_units != null" class="muted">已售 {{ product.sold_units }} 件 · 按已发货及已送达件数统计，含模拟订单</p>
        <dl v-if="Object.keys(product.attributes).length" class="product-attributes spec-grid">
          <div v-for="(value, key) in product.attributes" :key="key" class="spec-item">
            <dt>{{ key }}</dt>
            <dd>{{ value }}</dd>
          </div>
        </dl>

        <p class="product-service">正品保障 · 7 天无忧退货 · 在线客服随时响应</p>
        <div class="actions">
          <RouterLink class="link-button" :to="{ path: '/customer/chat', query: { sku: product.sku } }">咨询客服</RouterLink>
          <RouterLink class="button-secondary link-button" to="/customer/help">查看售后政策</RouterLink>
        </div>
        <div class="product-service-card">
          <div><strong>正品保障</strong><span>品牌直供，支持验货</span></div>
          <div><strong>配送</strong><span>全国包邮，48 小时内发出</span></div>
          <div><strong>售后</strong><span>7 天无忧退货，客服全程跟进</span></div>
        </div>
        <p class="product-note muted">想了解适配、库存或优惠细节，客服会结合订单和商品信息为你确认。</p>
      </div>
    </section>

    <section v-if="related.length" class="home-section">
      <header class="section-heading">
        <h2>同类推荐</h2>
        <RouterLink :to="{ path: '/products', query: { category: product.category } }">查看更多 →</RouterLink>
      </header>
      <div class="product-grid">
        <ProductCard v-for="item in related" :key="item.sku" :product="item" />
      </div>
    </section>
  </template>
</template>

<style scoped>
.spec-grid {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: .5rem;
  margin: .2rem 0;
}
.spec-item {
  display: grid;
  gap: .15rem;
  padding: .6rem .8rem;
  border: 1px solid var(--line);
  border-radius: .8rem;
  background: var(--surface-panel);
}
.spec-item dt {
  color: var(--muted-soft);
  font-size: .7rem;
  font-weight: 560;
  letter-spacing: .04em;
}
.spec-item dd {
  margin: 0;
  color: var(--ink-strong);
  font-size: .86rem;
  font-weight: 560;
  overflow-wrap: anywhere;
}
@media (max-width: 480px) {
  .spec-grid { grid-template-columns: 1fr; }
}
</style>
