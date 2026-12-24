<script setup lang="ts">
import { attributeSummary, type StoreProduct } from '../store'
import { money } from '../workspace'
import ProductArt from './ProductArt.vue'

defineProps<{ product: StoreProduct }>()
</script>

<template>
  <RouterLink class="product-card" :to="`/products/${product.sku}`">
    <ProductArt :sku="product.sku" :color="product.attributes.颜色" :category="product.category" :name="product.name" />
    <div class="product-card-body">
      <p class="product-card-meta">{{ product.category }}<template v-if="product.brand"> · {{ product.brand }}</template><template v-if="product.sold_units != null"> · 已售 {{ product.sold_units }} 件</template></p>
      <h3>{{ product.name }}</h3>
      <p class="product-card-attrs">{{ attributeSummary(product) || product.sku }}</p>
      <div class="product-card-foot">
        <strong class="numeric">{{ money(product.price_cents) }}</strong>
        <span class="product-card-stock" :data-in-stock="product.in_stock">{{ product.in_stock ? '现货' : '缺货' }}</span>
      </div>
    </div>
  </RouterLink>
</template>
