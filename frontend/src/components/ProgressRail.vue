<script setup lang="ts">
import { computed } from 'vue'
const props = defineProps<{ status: string; kind?: 'return' | 'exchange' }>()
const steps = computed(() => !props.kind ? ['揽收','运输','送达']
  : ['申请','审核','寄回','验收',props.kind === 'exchange' ? '换出' : '退款','完成'])
const position: Record<string, number> = {
  pending: 0, in_transit: 1, delivered: 2, requested: 0, approved: 1, rejected: 1,
  return_shipped: 2, inspected: 3, refund_approved: 4, refund_pending: 4,
  refund_failed: 4, replacement_shipped: 4, exchanged: 5, refunded: 5,
}
const index = computed(() => position[props.status])
</script>
<template>
  <ol v-if="index != null" class="rail" aria-label="进度">
    <li v-for="(step, i) in steps" :key="step" :class="{ filled: i <= index, blocked: i === index && ['rejected','refund_failed'].includes(status) }" :aria-current="i === index ? 'step' : undefined">{{ step }}</li>
  </ol>
</template>
<style scoped>
.rail { display:flex; margin:.6rem 0 .25rem; padding:0; list-style:none; font-size:.75rem }
.rail li { flex:1; text-align:center; color:var(--muted-soft); position:relative; line-height:1.5 }
li::before { content:''; display:block; margin:0 auto .4rem; width:10px; height:10px; border-radius:50%; background:var(--stroke); position:relative; z-index:1 }
li + li::after { content:''; position:absolute; right:50%; top:4px; width:100%; height:2px; background:var(--stroke) }
.rail .filled { color:var(--brand) }
.filled::before,.filled::after { background:var(--brand) }
[aria-current]::before { box-shadow:0 0 0 4px var(--tint) }
.blocked::before { background:var(--danger) }
</style>
