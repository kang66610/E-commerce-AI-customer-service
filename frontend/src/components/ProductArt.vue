<script setup lang="ts">
import { PhHeadphones, PhKeyboard, PhPackage, PhPlugs, PhSpeakerHigh, PhWatch } from '@phosphor-icons/vue'

import { computed, ref } from 'vue'
import DeviceDrawing from './DeviceDrawing.vue'

const props = defineProps<{ sku?: string; color?: string; category: string; name?: string; large?: boolean }>()
const failed = ref('')
const photo = computed(() => {
  const id = props.sku?.match(/^QJ-M(\d{3})$/)?.[1]
  return id ? `/goods/${Number(id)}.webp` : ''
})
const art = new Map([
  ['键盘', PhKeyboard], ['手表', PhWatch], ['耳机', PhHeadphones],
  ['音箱', PhSpeakerHigh], ['配件', PhPlugs],
])
</script>

<template>
  <div class="product-art" :class="{ large }" :data-category="category" role="img"
    :aria-label="name ? `${name} 商品图` : `${category}商品图`">
    <img v-if="photo && failed !== photo" :key="photo" class="goods-photo" :src="photo" alt=""
      :loading="large ? 'eager' : 'lazy'" decoding="async" @error="failed = photo">
    <DeviceDrawing v-else-if="sku?.match(/^QJ-(00[1-6]|1[0-2]\d\d|1300)$/) && art.has(category)"
      :category="category" :color="color" />
    <span v-else class="product-art-glyph" aria-hidden="true">
      <component :is="art.get(category) ?? PhPackage" weight="duotone" size="1em" />
    </span>
  </div>
</template>

<style scoped>
.goods-photo {
  position: absolute;
  z-index: 1;
  width: 90%;
  height: 90%;
  object-fit: contain;
  filter: drop-shadow(0 9px 8px #17365620);
}
</style>
