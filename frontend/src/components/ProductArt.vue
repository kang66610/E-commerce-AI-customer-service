<script setup lang="ts">
import { PhHeadphones, PhKeyboard, PhPackage, PhPlugs, PhSpeakerHigh, PhWatch } from '@phosphor-icons/vue'

import { computed, ref } from 'vue'
import DeviceDrawing from './DeviceDrawing.vue'

const props = defineProps<{ sku?: string; color?: string; category: string; name?: string; large?: boolean }>()
const failed = ref('')
const photo = computed(() => {
  const market = props.sku?.match(/^QJ-M(\d{3})$/)?.[1]
  if (market) return `/goods/${Number(market)}.webp`
  return props.sku?.match(/^QJ-\d{3,4}$/) ? `/goods/${props.sku.toLowerCase()}.webp` : ''
})
const hasPhoto = computed(() => Boolean(photo.value && failed.value !== photo.value))
const art = new Map([
  ['键盘', PhKeyboard], ['手表', PhWatch], ['耳机', PhHeadphones],
  ['音箱', PhSpeakerHigh], ['配件', PhPlugs],
])
</script>

<template>
  <div class="product-art" :class="{ large, 'has-photo': hasPhoto }" :data-category="category" role="img"
    :aria-label="name ? `${name} 商品图` : `${category}商品图`">
    <img v-if="hasPhoto" :key="photo" class="goods-photo" :src="photo" alt=""
      :loading="large ? 'eager' : 'lazy'" decoding="async" @error="failed = photo">
    <DeviceDrawing v-else-if="sku?.match(/^QJ-(00[1-6]|1[0-2]\d\d|1300)$/) && art.has(category)"
      :category="category" :color="color" />
    <span v-else class="product-art-glyph" aria-hidden="true">
      <component :is="art.get(category) ?? PhPackage" weight="duotone" size="1em" />
    </span>
  </div>
</template>

<style scoped>
.product-art.has-photo {
  background: radial-gradient(circle at 50% 42%, var(--surface) 0%, var(--surface-muted) 100%);
  box-shadow: inset 0 0 0 1px var(--line);
}
.product-art.has-photo::before,
.product-art.has-photo::after {
  display: none;
}
.goods-photo {
  position: absolute;
  z-index: 1;
  width: 88%;
  height: 88%;
  object-fit: contain;
  filter: drop-shadow(0 10px 10px #1736561f);
  transition: transform .36s var(--ease);
}
:global(.product-card:hover) .goods-photo {
  transform: scale(1.045);
}
</style>
