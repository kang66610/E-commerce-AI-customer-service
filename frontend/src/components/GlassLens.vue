<script setup lang="ts">
import { onMounted, onUnmounted, ref, shallowRef, useId } from 'vue'
import { createRefractionMap, type RefractionMap } from '../glass/refractionMap'

const props = defineProps<{ radius?: number }>()
const layer = ref<HTMLSpanElement>()
const filterId = 'qianji-lens-' + useId()
const map = shallowRef<RefractionMap | null>(null)
let observer: ResizeObserver | undefined

onMounted(() => {
  if (!layer.value || !CSS.supports('backdrop-filter', 'url(#lens)')) return
  observer = new ResizeObserver(([entry]) => {
    const { width, height } = entry.contentRect
    if (!width || !height) return
    const ratio = Math.min(1, 480 / width, 240 / height)
    const radius = props.radius ?? Math.min(width, height) / 2
    map.value = createRefractionMap('rounded', width * ratio, height * ratio, radius * ratio,
      .34, { width: radius, height: radius })
  })
  observer.observe(layer.value)
})
onUnmounted(() => observer?.disconnect())
</script>

<template>
  <span ref="layer" class="optical-layer" aria-hidden="true"
    :style="map ? { backdropFilter: `url(#${filterId}) saturate(145%) blur(1px)` } : undefined">
    <svg v-if="map" width="0" height="0" focusable="false">
      <defs>
        <filter :id="filterId" x="0" y="0" width="100%" height="100%" color-interpolation-filters="sRGB">
          <feImage :href="map.href" width="100%" height="100%" preserveAspectRatio="none" result="offsets" />
          <feDisplacementMap in="SourceGraphic" in2="offsets" :scale="map.scale" xChannelSelector="R" yChannelSelector="G" />
        </filter>
      </defs>
    </svg>
  </span>
</template>
