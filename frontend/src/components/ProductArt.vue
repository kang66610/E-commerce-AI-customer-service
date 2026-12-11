<script setup lang="ts">
import { PhHeadphones, PhKeyboard, PhPackage, PhPlugs, PhSpeakerHigh, PhWatch } from '@phosphor-icons/vue'

defineProps<{ category: string; name?: string; large?: boolean }>()
const art = new Map([
  ['键盘', PhKeyboard], ['手表', PhWatch], ['耳机', PhHeadphones],
  ['音箱', PhSpeakerHigh], ['配件', PhPlugs],
])
</script>

<template>
  <div class="product-art" :class="{ large }" :data-category="category" role="img"
    :aria-label="name ? `${name} 商品图` : `${category}商品图`">
    <span class="product-art-glyph" aria-hidden="true">
      <component :is="art.get(category) ?? PhPackage" weight="duotone" size="1em" />
    </span>
  </div>
</template>
