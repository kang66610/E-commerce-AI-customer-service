<script setup lang="ts">
import { computed } from 'vue'

const props = defineProps<{ category: string; color?: string }>()
const finishes: Record<string, string> = {
  白色: '#fafbfc', 黑色: '#29303c', 深灰: '#495260', 灰色: '#8894a3',
  银色: '#c4cdd6', 蓝色: '#476696', 金色: '#e7bd83', 原木色: '#dda971',
}
const finish = computed(() => finishes[props.color || ''] || '#74869c')
</script>

<template>
  <svg viewBox="0 0 240 160" aria-hidden="true" :fill="finish">
    <g v-if="category === '键盘'" transform="rotate(-10 120 80)">
      <rect x="16" y="38" width="208" height="93" rx="10" fill="#384355"/>
      <rect x="16" y="32" width="208" height="93" rx="10"/>
      <g v-for="row in 5" :key="row" :transform="`translate(24 ${23 + row * 16})`">
        <rect v-for="col in 12" :key="col" :x="16*(col-1)" width="14" height="13" rx="3"
          :fill="row === 1 && col === 1 ? '#ff9169' : col > 10 ? '#91acc5' : '#e0e6ef'"/>
      </g>
      <rect x="72" y="103" width="95" height="13" fill="#adbdd3" rx="3"/>
    </g>
    <g v-else-if="category === '手表'" transform="rotate(14 120 80)">
      <rect x="91" y="3" width="58" height="154" rx="18"/>
      <rect x="163" y="59" width="8" height="17" rx="4" fill="#55687b"/>
      <circle cx="120" cy="80" r="50" stroke="#8290a1" stroke-width="2"/>
      <circle cx="120" cy="80" r="43" fill="#182331"/>
      <path v-for="n in 12" :key="n" d="M120 42v6" stroke="#d8e8f9" stroke-width="2" :transform="`rotate(${n*30} 120 80)`"/>
      <path d="M100 66l20 14 24-20" fill="none" stroke="white" stroke-width="4" stroke-linecap="round"/>
      <path d="M119 74l6 36" stroke="#ff815e" stroke-width="2"/>
    </g>
    <g v-else-if="category === '耳机'" transform="rotate(-12 120 80)">
      <path d="M56 98V80a64 64 0 0 1 128 0v18" fill="none" :stroke="finish" stroke-width="16"/>
      <g v-for="side in [1,-1]" :key="side" :transform="`translate(120 0) scale(${side} 1) rotate(14 60 110)`">
        <rect x="32" y="77" width="34" height="70" rx="16" fill="#344054"/>
        <rect x="51" y="78" width="29" height="68" rx="14"/>
        <path d="M65 89v25" stroke="#b5c4d6" stroke-width="3" stroke-linecap="round"/>
      </g>
    </g>
    <g v-else-if="category === '音箱'">
      <rect x="69" y="19" width="102" height="130" rx="26"/>
      <ellipse cx="120" cy="29" rx="47" ry="16" fill="#222f41"/>
      <path d="M89 29h10m17-5 9 5-9 5zM141 29h10m-5-5v10" stroke="white" stroke-width="2"/>
      <g v-for="i in 12" :key="i">
        <circle v-for="j in 12" :key="j" :cx="75+j*7" :cy="49+i*7" r="1.8" fill="#111d32" opacity=".52"/>
      </g>
    </g>
    <g v-else transform="rotate(-12 120 80)">
      <rect x="40" y="45" width="160" height="83" rx="26" fill="#435065"/>
      <rect x="40" y="34" width="160" height="83" rx="26"/>
      <ellipse cx="120" cy="75" rx="43" ry="31" fill="none" stroke="#9cb2ce" stroke-width="3"/>
      <path d="M125 54l-21 24h14l-5 19 23-27h-15z" fill="#77a4d5"/>
      <rect x="110" y="119" width="20" height="6" rx="3" fill="#101c2e"/>
    </g>
  </svg>
</template>

<style scoped>
svg { position:absolute; z-index:1; width:86%; height:86%; filter:drop-shadow(0 9px 6px #20335036) }
</style>
