<script setup lang="ts">
import { computed } from 'vue'
import type { TraceNode } from '../chat'
const props = defineProps<{ nodes: (Partial<TraceNode> & {state?:string})[]; live?:boolean }>()
const replies:Record<string,string> = { OK:'已完成', EMPTY:'需补充或暂无结果', NOT_FOUND:'未找到', NO_EVIDENCE:'暂无依据', UNAVAILABLE:'暂不可用' }
const done = computed(()=>props.nodes.filter(n=>n.status).length)
const issues = computed(()=>props.nodes.filter(n=>n.status && n.status !== 'OK').length)
</script>
<template>
  <details class="task-summary" :open="live || issues > 0">
    <summary>{{ live ? '千姬正在处理' : '处理详情' }} · {{ done }}/{{ nodes.length }} 项已处理 <small v-if="issues">{{ issues }} 项需关注</small></summary>
    <progress :value="done" :max="nodes.length" aria-label="任务进度" />
    <div v-for="n in nodes" :key="n.node" class="split-line" :class="{ issue:n.status && n.status !== 'OK' }">
      <span>{{ n.label }}</span><span>{{ n.status ? replies[n.status] ?? n.status : '等待结果' }}</span>
    </div>
  </details>
</template>
<style scoped>
.task-summary { padding:.6rem .8rem; font-size:.79rem; background:var(--tint-soft); border:1px solid var(--tint-border); border-radius:1rem; color:var(--brand-deep) }
summary { cursor:pointer; font-weight:600 }
progress { width:100%; height:.45rem; accent-color:var(--brand) }
.split-line { margin-top:.45rem; flex-wrap:wrap }
small,.issue { color:var(--warning) }
</style>
