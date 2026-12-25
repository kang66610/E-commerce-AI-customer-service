<script setup lang="ts">
import { computed } from 'vue'
import { PhChatCircleDots } from '@phosphor-icons/vue'
import { attributeSummary, type StoreProduct } from '../store'
import { money } from '../workspace'
import ProductArt from './ProductArt.vue'

const props = defineProps<{ product: StoreProduct }>()
const priceParts = computed(() => {
  const formatted = money(props.product.price_cents).replace(/^¥\s*/, '')
  const [intPart, decPart] = formatted.split('.')
  return { intPart, decPart: decPart ?? '' }
})
</script>

<template>
  <article class="product-card">
    <RouterLink class="product-card-link" :to="`/products/${product.sku}`">
      <ProductArt :sku="product.sku" :color="product.attributes.颜色" :category="product.category" :name="product.name" />
      <div class="product-card-body">
        <p class="product-card-meta">{{ product.category }}<template v-if="product.brand"> · {{ product.brand }}</template><template v-if="product.sold_units != null"> · 已售 {{ product.sold_units }} 件</template></p>
        <h3>{{ product.name }}</h3>
        <p class="product-card-attrs">{{ attributeSummary(product) || product.sku }}</p>
        <div class="product-card-foot">
          <strong class="numeric price-tag"><span class="price-sym">¥</span><span class="price-int">{{ priceParts.intPart }}</span><span v-if="priceParts.decPart && priceParts.decPart !== '00'" class="price-dec">.{{ priceParts.decPart }}</span></strong>
          <span class="product-card-stock" :data-in-stock="product.in_stock"><i aria-hidden="true"></i>{{ product.in_stock ? '现货' : '缺货' }}</span>
        </div>
      </div>
    </RouterLink>
    <RouterLink class="card-quick-chat" :to="{ path: '/customer/chat', query: { sku: product.sku } }"
      :aria-label="`咨询 ${product.name}`">
      <PhChatCircleDots :size="14" weight="duotone" aria-hidden="true" />咨询这款
    </RouterLink>
  </article>
</template>

<style scoped>
.product-card { position: relative; padding: .6rem; }
.product-card-link { display: flex; flex-direction: column; gap: .8rem; color: inherit; text-decoration: none; height: 100%; }
.price-tag { display: inline-flex; align-items: baseline; line-height: 1.1; letter-spacing: -.02em; }
.price-sym { font-size: .78em; margin-right: .08rem; font-weight: 600; opacity: .88; }
.price-int { font-size: 1.08rem; font-weight: 680; }
.price-dec { font-size: .76em; font-weight: 600; opacity: .85; }
.product-card-stock { display: inline-flex; align-items: center; gap: .3rem; font-size: .7rem; font-weight: 550; }
.product-card-stock i { width: .38rem; height: .38rem; border-radius: 50%; background: currentColor; }
.card-quick-chat {
  position: absolute;
  top: 1rem;
  right: 1rem;
  z-index: 2;
  display: inline-flex;
  align-items: center;
  gap: .28rem;
  padding: .28rem .62rem;
  border-radius: 99rem;
  border: 1px solid var(--card-border);
  background: var(--surface-overlay);
  backdrop-filter: blur(10px);
  color: var(--brand-deep);
  font-size: .72rem;
  font-weight: 600;
  text-decoration: none;
  box-shadow: var(--shadow-xs);
  opacity: 0;
  translate: 0 4px;
  pointer-events: none;
  transition: opacity .18s var(--ease), translate .18s var(--ease), background-color .16s var(--ease);
}
.card-quick-chat:hover { background: var(--tint); border-color: var(--tint-border); }
@media (hover: hover) and (pointer: fine) {
  .product-card:is(:hover, :focus-within) .card-quick-chat {
    opacity: 1;
    translate: 0 0;
    pointer-events: auto;
  }
}
@media (hover: none) {
  .card-quick-chat { display: none; }
}
</style>
