<script setup lang="ts">
import { onMounted, onUnmounted, ref, watch } from 'vue'

const props = defineProps<{ values: number[]; maximum: number; selectedIndex: number; tone: string }>()
const canvas = ref<HTMLCanvasElement | null>(null)
let observer: ResizeObserver | undefined

function draw() {
  const element = canvas.value
  const context = element?.getContext('2d')
  if (!element || !context || !props.values.length) return
  const { width, height } = element.getBoundingClientRect()
  if (width <= 0 || height <= 0) return

  const density = Math.min(window.devicePixelRatio || 1, 2)
  const pixelWidth = Math.round(width * density)
  const pixelHeight = Math.round(height * density)
  if (element.width !== pixelWidth) element.width = pixelWidth
  if (element.height !== pixelHeight) element.height = pixelHeight
  context.setTransform(density, 0, 0, density, 0, 0)
  context.clearRect(0, 0, width, height)

  const style = getComputedStyle(element)
  const ink = style.getPropertyValue('--chart-dark').trim() || '#1d5d86'
  const fill = style.getPropertyValue('--chart-soft').trim() || '#e0effb'
  const top = 6
  const bottom = height - 6
  const points = props.values.map((value, index) => ({
    x: (index + .5) * width / props.values.length,
    y: bottom - (value / props.maximum) * (bottom - top),
  }))
  const first = points[0]
  const last = points[points.length - 1]
  const selected = points[props.selectedIndex]

  function trace(target: CanvasRenderingContext2D) {
    target.beginPath()
    target.moveTo(first.x, first.y)
    for (const point of points.slice(1)) target.lineTo(point.x, point.y)
  }

  if (points.length > 1) {
    trace(context)
    context.lineTo(last.x, bottom)
    context.lineTo(first.x, bottom)
    context.closePath()
    const gradient = context.createLinearGradient(0, top, 0, bottom)
    gradient.addColorStop(0, fill)
    gradient.addColorStop(1, 'rgba(255, 255, 255, 0)')
    context.fillStyle = gradient
    context.fill()

    trace(context)
    context.strokeStyle = ink
    context.lineWidth = 2.25
    context.lineCap = 'round'
    context.lineJoin = 'round'
    context.stroke()
  }

  if (selected) {
    context.save()
    context.beginPath()
    context.moveTo(selected.x, top)
    context.lineTo(selected.x, height)
    context.strokeStyle = ink
    context.lineWidth = 1
    context.globalAlpha = 0.45
    context.setLineDash([3, 4])
    context.stroke()
    context.restore()
  }
  const dots = points.length <= 14 ? points : selected ? [selected] : []
  for (const point of dots) {
    context.beginPath()
    context.arc(point.x, point.y, point === selected ? 4.25 : 2.75, 0, 2 * Math.PI)
    context.fillStyle = point === selected ? '#f8fcff' : ink
    context.fill()
    if (point === selected) {
      context.strokeStyle = ink
      context.lineWidth = 2.25
      context.stroke()
    }
  }
}

onMounted(() => {
  if (!canvas.value) return
  observer = new ResizeObserver(draw)
  observer.observe(canvas.value)
  draw()
})
watch(() => [props.values, props.maximum, props.selectedIndex, props.tone], draw, { flush: 'post' })
onUnmounted(() => observer?.disconnect())
</script>

<template>
  <canvas ref="canvas" class="trend-line" aria-hidden="true"></canvas>
</template>

<style scoped>
.trend-line { position: absolute; inset: 0; width: 100%; height: 100%; pointer-events: none; }
</style>
