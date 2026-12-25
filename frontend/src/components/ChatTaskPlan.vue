<script setup lang="ts">
import { computed } from 'vue'
import type { PlanningStep } from '../chat'

const props = defineProps<{ steps: PlanningStep[]; historical?: boolean; live?: boolean }>()

const processed = computed(() => props.steps.filter(step => ['completed','blocked','skipped'].includes(step.status)).length)
const names: Record<string, string> = {
  purchase: '定位历史订单商品', exchange_eligibility: '核对换货条件', return_eligibility: '核对退货资格',
  alternatives: '比较同类商品', confirmation: '确认售后申请', submit_after_sale: '复核并提交售后申请',
}
const statuses: Record<PlanningStep['status'], string> = {
  pending: '待执行', running: '执行中', completed: '已完成', blocked: '未通过', skipped: '已跳过', waiting: '等待你确认',
}

function statusLabel(step: PlanningStep, historical: boolean) {
  if (step.status !== 'waiting') return statuses[step.status]
  if (historical) return '当时待确认'
  if (step.expires_at && Date.parse(step.expires_at) <= Date.now()) return '确认已过期'
  return step.key === 'purchase' ? '等待你补充' : statuses.waiting
}
</script>

<template>
  <section class="task-plan" aria-label="动态任务计划" :aria-live="live ? 'polite' : undefined">
    <details :open="live || processed !== steps.length || steps.some(step => step.status === 'blocked')">
    <summary>动态任务计划 · 已处理 {{ processed }}/{{ steps.length }} 项</summary>
    <progress aria-label="计划进度" :value="processed" :max="steps.length" />
    <ol>
      <li v-for="step in steps" :key="step.key" :data-step-status="step.status">
        <div class="task-step">
          <strong>{{ names[step.key] ?? '处理任务' }}</strong>
          <span>{{ statusLabel(step, Boolean(historical)) }}</span>
        </div>
        <p v-if="step.detail">{{ step.detail }}</p>
      </li>
    </ol>
    </details>
  </section>
</template>

<style scoped>
.task-plan { margin: .55rem 0; padding: .7rem .85rem; border: 1px solid var(--line); border-radius: .85rem; background: var(--surface-panel); }
progress { width:100%; accent-color:var(--brand); height:.5rem }
.task-plan summary { cursor:pointer; font-weight:600; margin: 0 0 .45rem; font-size: .86rem; }
.task-plan ol { margin: 0; padding-inline-start: 1.15rem; }
.task-plan li { padding: .32rem 0; font-size: .79rem; }
.task-plan li + li { border-top: 1px solid var(--line); }
.task-step { display: flex; flex-wrap: wrap; align-items: baseline; justify-content: space-between; gap: .25rem .85rem; }
.task-step span { color: var(--muted); font-size: .72rem; white-space: nowrap; }
.task-plan p { margin: .22rem 0 0; color: var(--muted); overflow-wrap: anywhere; }
[data-step-status="waiting"] .task-step span { color: var(--warning); font-weight: 650; }
[data-step-status="completed"] .task-step span { color: var(--success); }
[data-step-status="running"] .task-step span { color: var(--info); }
</style>
