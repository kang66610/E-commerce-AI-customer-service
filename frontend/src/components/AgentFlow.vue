<script setup lang="ts">
import { computed, ref, watch } from 'vue'

export type TraceSpan = {
  name:string; status:string; ms:number; offset_ms?:number; parent?:number|null
  cycle?:number; batch?:string[]; retry?:boolean|string[]; delegation?:string
  cached_tokens?:number; input_tokens?:number; output_tokens?:number; model?:string; cost_cny?:number|null; call_ms?:number
}
const props = defineProps<{ spans:TraceSpan[] }>()
const selected = ref(-1)
watch(()=>props.spans,()=>selected.value=-1)
const labels: Record<string,string> = {
  candidates:'候选筛选',bm25:'关键词召回',vector:'向量召回',embedding:'查询向量',rerank:'候选精排',rewrite:'查询改写',
  'tool.query_purchase_history':'购买记录','tool.compare_products':'比较商品','tool.check_exchange_eligibility':'换货核验',
  supervisor:'任务调度',router:'意图识别',verifier:'结果核验',reply:'整合回复',commit:'事务提交',
  order:'订单',product:'商品',faq:'政策',ticket:'工单',image:'识图',action:'订单操作',
  planning:'售后规划',exchange:'换货',handoff:'人工交接',smalltalk:'问候',
  'delegate.purchase':'查询购买记录','delegate.exchange_eligibility':'换货资格',
  'delegate.return_eligibility':'退货资格','delegate.alternatives':'对比替代商品',
  'delegate.order.category':'核实订单品类','delegate.order.handoff':'复用物流证据','model.usage':'模型调用',
  'decision.product':'商品选择','decision.faq':'政策选择','decision.order':'查询优先级',
  'tool.search_products':'商品检索','tool.query_logistics':'物流查询','tool.query_payment':'支付查询',
  'tool.query_order':'订单核实','tool.check_return_eligibility':'退货核验',
  'model.classify':'意图分类','model.compose':'回复导语',retrieval:'知识检索',
}
const label = (key:string)=>labels[key.replace(/^agent\./,'')] ?? key
const statuses:Record<string,string> = {completed:'完成',failed:'失败',timeout:'超时',rejected:'已拒绝',OK:'完成',ok:'完成',EMPTY:'待补充',UNAVAILABLE:'不可用',error:'异常',
  NOT_FOUND:'未找到',NO_EVIDENCE:'缺少依据',NOT_ELIGIBLE:'未满足条件',replan:'重新规划',fallback:'已降级',unreported:'用量未知'}
const rows = computed(()=>props.spans.map((s,i)=>({...s,i})))
const calls = computed(()=>rows.value.filter(s=>s.name==='model.usage'))
const usage = computed(()=>calls.value.filter(s=>s.input_tokens!=null))
const priced = computed(()=>calls.value.filter(s=>s.cost_cny!=null))
const waves = computed(()=>rows.value.filter(s=>s.name==='supervisor').map(s=>({
  ...s, agents:rows.value.filter(a=>a.name.startsWith('agent.') && a.cycle===s.cycle),
  check:rows.value.find(a=>a.name==='verifier' && a.cycle===s.cycle)
})))
function timing(agent:TraceSpan, group:TraceSpan[]) {
  const start = Math.min(...group.map(s=>s.offset_ms ?? 0))
  const duration = Math.max(1,...group.map(s=>(s.offset_ms ?? 0)+s.ms-start))
  return { marginLeft: ((agent.offset_ms ?? 0)-start)*100/duration+'%', width: agent.ms*100/duration+'%' }
}
const focus = computed(()=>rows.value[selected.value] ?? waves.value[0]?.agents[0])
const detail = computed(()=>rows.value.filter(s=>{
  let parent=s.parent
  while(parent!=null && parent>=0 && parent<s.i) {
    if(parent===focus.value?.i)return true
    const next=rows.value[parent]?.parent
    if(next==null || next>=parent)break
    parent=next
  }
  return false
}).filter(s=>!s.name.startsWith('agent.') && s.name!==focus.value?.name.replace('agent.','')))
</script>

<template>
  <section v-if="waves.length" class="flow" aria-label="多智能体执行拓扑">
    <header class="split-line"><strong>Supervisor 协作轨迹</strong><small>{{ waves.length }} 轮调度</small></header>
    <div class="edge">意图识别</div>
    <div v-for="wave in waves" :key="wave.i" class="wave">
      <small>第 {{ wave.cycle }} 轮 · {{ wave.agents.length > 1 ? '并行分派' : '单项分派' }}</small>
      <div class="branches">
        <button v-for="agent in wave.agents" :key="agent.i" class="button-secondary branch"
          :aria-pressed="focus?.i===agent.i" @click="selected=agent.i">
          <strong>{{ label(agent.name) }}{{ agent.retry ? ' · 重试' : '' }}</strong>
          <span v-if="wave.agents.length>1" class="track" aria-hidden="true"><i :style="timing(agent,wave.agents)" /></span>
          <small>{{ statuses[agent.status] ?? agent.status }} · {{ agent.ms }} ms</small>
        </button>
      </div>
      <div v-if="wave.check" class="edge">核验 {{ wave.check.ms }} ms
        <template v-if="wave.check.delegation"> · {{ wave.check.delegation==='order→product' ? '订单' : '识图' }} → 商品</template>
        <template v-if="Array.isArray(wave.check.retry) && wave.check.retry.length"> · 重试 {{ wave.check.retry.map(label).join('、') }}</template>
        <template v-else-if="wave.check.status==='error'"> · 证据未通过</template>
      </div>
    </div>
    <div v-if="spans.some(s=>s.name==='reply')" class="edge">整合回复</div>
    <div v-if="focus" class="focus">
      <strong>{{ label(focus.name) }}专家</strong> · 起始 +{{ focus.offset_ms }} ms
      <p v-for="s in detail" :key="s.i" class="split-line"><span>{{ label(s.name) }}</span><small>{{ statuses[s.status] ?? s.status }} · {{ s.call_ms ?? s.ms }} ms</small></p>
      <p v-if="!detail.length">本节点无下级调用记录</p>
    </div>
    <details v-if="calls.length">
      <summary>模型调用 {{ calls.length }} 次 · {{ usage.length ? usage.reduce((n,c)=>n+(c.input_tokens??0)+(c.output_tokens??0),0)+' Token' : '用量未返回' }}</summary>
      <p v-for="c in calls" :key="c.i">{{ c.model }} · {{ c.call_ms }} ms ·
        {{ c.input_tokens==null ? '用量未知' : '输入 '+c.input_tokens+' / 输出 '+c.output_tokens }}
        <template v-if="c.cached_tokens"> · 缓存命中 {{ c.cached_tokens }}</template>
        {{ c.cost_cny==null ? '' : ' · 估算 ¥'+c.cost_cny.toFixed(6) }}</p>
      <small v-if="priced.length<calls.length">部分调用缺少用量或费率，未计入估算。</small>
    </details>
    <small v-else>本次没有模型调用记录</small>
  </section>
</template>

<style scoped>
.flow { scroll-margin-top:90px; margin:12px 0; padding:14px; border:1px solid var(--line); border-radius:18px; background:var(--surface-panel); font-size:.8rem; overflow-wrap:anywhere }
.wave,.edge { text-align:center; color:var(--muted); margin:7px 0 }
.wave::before,.edge::before { content:''; display:block; height:12px; width:2px; background:var(--tint-border); margin:3px auto }
.branches { display:grid; grid-template-columns:repeat(auto-fit,minmax(min(105px,100%),1fr)); gap:7px; margin:9px 0 }
.track { height:4px; border-radius:5px; background:var(--tint-soft); width:90%; justify-self:center; overflow:hidden }
.track i { display:block; height:100%; min-width:2px; background:linear-gradient(90deg,var(--chart-blue),var(--chart-violet)); border-radius:inherit }
.flow .branch { display:grid; grid-template-columns:minmax(0,1fr); height:auto; min-width:0; gap:4px; padding:9px 4px; font-size:.8rem; border-radius:14px; white-space:normal }
.flow .branch[aria-pressed=true] { border-color:var(--focus-ring); background:var(--tint); box-shadow:var(--edge) }
.focus { border-top:1px solid var(--line); padding:10px 0; margin-top:10px }
.flow p { margin:5px 0; font-size:.76rem }
.flow summary { cursor:pointer; color:var(--brand) }
</style>
