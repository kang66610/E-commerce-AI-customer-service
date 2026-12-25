<script setup lang="ts">
import { computed, ref, watch } from 'vue'

type Count = { key: string; label: string; count: number }
const props = defineProps<{ drillable?:boolean; title: string; items: Count[]; mode: 'ring' | 'bar' }>()
const emit = defineEmits<{choose:[value:string]}>()
const palette = ['#4686b8', '#4b9e92', '#8579b8', '#b98950', '#a9637e', '#719967', '#5c899e', '#ad775e', '#7481a9']
const formatter = new Intl.NumberFormat('zh-CN')
const percentages = new Intl.NumberFormat('zh-CN', { style: 'percent', minimumFractionDigits: 1, maximumFractionDigits: 1 })
const total = computed(() => props.items.reduce((sum, item) => sum + item.count, 0))
const maximum = computed(() => Math.max(1, ...props.items.map(item => item.count)))
const segments = computed(() => props.items.map((item, index) => ({
  ...item, color: palette[index % palette.length], share: total.value ? item.count / total.value : 0,
})))
const arcs = computed(() => {
  let count = 0
  return segments.value.filter(item => item.count > 0).map(item => {
    const start = count / total.value
    count += item.count
    return { ...item, start, end: count / total.value }
  })
})
const gradient = computed(() => arcs.value.length
  ? `conic-gradient(${arcs.value.map(item => `${item.color} ${item.start * 100}% ${item.end * 100}%`).join(', ')})`
  : '')
const pointerKey = ref<string | null>(null)
const focusKey = ref<string | null>(null)
const highlighted = computed(() => arcs.value.find(item => item.key === (pointerKey.value ?? focusKey.value)))
const highlightedGradient = computed(() => {
  const item = highlighted.value
  if (!item) return ''
  const start = item.start * 100
  const end = item.end * 100
  return `conic-gradient(transparent 0 ${start}%, ${item.color} ${start}% ${end}%, transparent ${end}% 100%)`
})

function trackSector(event: PointerEvent) {
  const box = (event.currentTarget as HTMLElement).getBoundingClientRect()
  const x = (event.clientX - box.left) * 2 / box.width - 1
  const y = (event.clientY - box.top) * 2 / box.height - 1
  const radius = Math.hypot(x, y)
  if (radius < .64 || radius > 1) {
    pointerKey.value = null
    return
  }
  const angle = (Math.atan2(x, -y) / (2 * Math.PI) + 1) % 1
  pointerKey.value = arcs.value.find(item => angle >= item.start && angle < item.end)?.key ?? null
}

watch(() => props.mode, () => { pointerKey.value = focusKey.value = null })
</script>

<template>
  <div class="distribution-chart">
    <p v-if="total === 0" class="distribution-empty">暂无记录。</p>
    <div v-else-if="mode === 'ring'" class="distribution-ring-layout">
      <div class="distribution-ring-stack">
        <div class="distribution-ring" role="img" :aria-label="`${title}占比，合计 ${formatter.format(total)}`"
          :style="{ backgroundImage: gradient }" @pointermove="trackSector" @pointerleave="pointerKey = null" @pointercancel="pointerKey = null">
          <Transition name="distribution-sector">
            <span v-if="highlighted" class="distribution-ring-highlight" aria-hidden="true" :style="{ backgroundImage: highlightedGradient }"></span>
          </Transition>
          <div class="distribution-ring-total" aria-hidden="true">
            <strong class="numeric">{{ formatter.format(total) }}</strong><small>合计</small>
          </div>
        </div>
        <Transition name="distribution-tooltip">
          <div v-if="highlighted" class="distribution-tooltip" role="tooltip">
            <strong>{{ highlighted.label }}</strong><span class="numeric">{{ percentages.format(highlighted.share) }}</span>
          </div>
        </Transition>
      </div>
      <ul class="distribution-legend" :aria-label="`${title}明细`">
        <li v-for="item in segments" :key="item.key" :tabindex="item.count > 0 ? 0 : undefined"
          :class="{ 'distribution-active': highlighted?.key === item.key, drillable }"
          :role="drillable ? 'button' : undefined" @click="drillable && item.count && emit('choose',item.key)"
          @keydown.enter.prevent="drillable && item.count && emit('choose',item.key)" @keydown.space.prevent="drillable && item.count && emit('choose',item.key)"
          @focus="focusKey = item.count > 0 ? item.key : null" @blur="focusKey = null"
          @pointerenter="pointerKey = item.count > 0 ? item.key : null" @pointerleave="pointerKey = null">
          <span class="distribution-dot" :style="{ backgroundColor: item.color }" aria-hidden="true"></span>
          <span>{{ item.label }}</span>
          <span class="distribution-stat">
            <strong class="numeric">{{ formatter.format(item.count) }}</strong>
            <small>{{ percentages.format(item.share) }}</small>
          </span>
        </li>
      </ul>
    </div>
    <ul v-else class="distribution-bars" :aria-label="`${title}明细`">
      <li v-for="item in items" :key="item.key" :class="{drillable}" :role="drillable ? 'button' : undefined" :tabindex="drillable && item.count ? 0 : undefined"
        @click="drillable && item.count && emit('choose', item.key)" @keydown.enter.prevent="drillable && item.count && emit('choose', item.key)" @keydown.space.prevent="drillable && item.count && emit('choose', item.key)">
        <div><span>{{ item.label }}</span><strong class="numeric">{{ formatter.format(item.count) }}</strong></div>
        <div class="distribution-track" aria-hidden="true"><span :style="{ width: `${item.count / maximum * 100}%` }"></span></div>
      </li>
    </ul>
  </div>
</template>

<style scoped>
.drillable { cursor:pointer }
.drillable:hover { background:var(--tint-soft) }
.distribution-chart { container-type: inline-size; }
.distribution-empty { color: var(--muted); font-size: .82rem; padding-block: .3rem; }
.distribution-ring-layout { display: grid; grid-template-columns: minmax(5.4rem, .86fr) minmax(0, 1.15fr); gap: .8rem; align-items: center; }
.distribution-ring-stack { position: relative; width: 100%; max-width: 9rem; justify-self: center; }
.distribution-ring { position: relative; width: 100%; aspect-ratio: 1; border-radius: 50%; }
.distribution-ring-highlight {
  position: absolute; inset: 0; border-radius: 50%; pointer-events: none; transform: scale(1.08);
  mask-image: radial-gradient(circle closest-side, transparent 63%, #000 65%);
}
.distribution-sector-enter-active, .distribution-sector-leave-active { transition: transform .15s ease, opacity .15s ease; }
.distribution-sector-enter-from, .distribution-sector-leave-to { transform: scale(1); opacity: 0; }
.distribution-ring-total { position: absolute; inset: 18%; display: grid; place-content: center; text-align: center; padding: .15rem; background: var(--surface); border-radius: 50%; pointer-events: none; }
.distribution-ring-total strong { font-size: clamp(.9rem, 1.8vw, 1.45rem); line-height: 1.12; overflow-wrap: anywhere; }
.distribution-ring-total small, .distribution-stat small { color: var(--muted); font-size: .68rem; }
.distribution-tooltip {
  position: absolute; z-index: 1; inset-inline-start: 0; bottom: calc(100% - .45rem); pointer-events: none;
  display: flex; align-items: baseline; gap: .45rem; width: max-content; max-width: min(11rem, 100cqw);
  padding: .32rem .55rem; color: var(--ink-strong); background: var(--surface-float); border: 1px solid var(--stroke);
  border-radius: .5rem; box-shadow: var(--shadow-sm); font-size: .75rem;
}
.distribution-tooltip > span { white-space: nowrap; color: var(--chart-dark, var(--brand-deep)); font-weight: 650; }
.distribution-tooltip-enter-active, .distribution-tooltip-leave-active { transition: opacity .13s ease, translate .13s ease; }
.distribution-tooltip-enter-from, .distribution-tooltip-leave-to { opacity: 0; translate: 0 3px; }
.distribution-legend, .distribution-bars { list-style: none; padding: 0; margin: 0; }
.distribution-legend { display: grid; gap: .29rem; }
.distribution-legend li { display: grid; grid-template-columns: auto minmax(0, 1fr) auto; gap: .35rem; align-items: baseline; font-size: .75rem; border-radius: .2rem; }
.distribution-legend li:focus-visible { outline: 1px solid var(--chart-color, var(--focus-ring)); outline-offset: 2px; }
.distribution-active { color: var(--chart-dark, var(--brand-deep)); background: var(--chart-soft, var(--tint)); }
.distribution-dot { width: .45rem; height: .45rem; border-radius: 50%; align-self: center; }
.distribution-stat { display: grid; text-align: end; line-height: 1.16; font-variant-numeric: tabular-nums; }
.distribution-bars li { display: grid; gap: .28rem; margin-top: .55rem; }
.distribution-bars li > div:first-child { display: flex; align-items: baseline; justify-content: space-between; gap: .5rem; font-size: .75rem; }
.distribution-track { height: .36rem; border-radius: 999px; background: var(--chart-soft); overflow: hidden; }
.distribution-track > span { display: block; height: 100%; border-radius: inherit; background: var(--chart-color); }
@media (prefers-reduced-motion: no-preference) {
  .distribution-ring-layout, .distribution-bars { animation: distribution-chart-enter .25s ease-out backwards; }
  .distribution-track > span {
    transform-origin: left center;
    animation: distribution-bar-enter .3s ease-out backwards;
    transition: width .25s ease, filter .16s ease;
  }
  .distribution-bars li:hover .distribution-track > span { filter: brightness(1.14); }
  .distribution-legend li { transition: color .15s ease, background-color .15s ease; }
}
@keyframes distribution-chart-enter {
  from { opacity: .7; transform: translateY(4px); }
  to { opacity: 1; transform: translateY(0); }
}
@keyframes distribution-bar-enter {
  from { transform: scaleX(0); }
  to { transform: scaleX(1); }
}
@container (max-width: 215px) {
  .distribution-ring-layout { grid-template-columns: minmax(0, 1fr); gap: .55rem; }
  .distribution-ring-stack { max-width: 6.5rem; }
  .distribution-tooltip { inset-inline-start: 50%; transform: translateX(-50%); }
  .distribution-stat { display: flex; align-items: baseline; gap: .3rem; }
}
@media (prefers-reduced-motion: reduce) {
  .distribution-ring-highlight { transform: none; filter: brightness(1.12); }
  .distribution-sector-enter-active, .distribution-sector-leave-active,
  .distribution-tooltip-enter-active, .distribution-tooltip-leave-active { transition: none; }
}
</style>
