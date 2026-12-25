<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { money } from '../workspace'
export type TurnRow = {
  usage?: {calls:number; input:number; output:number; cost:number; missing:number; priced:number}
  id:string; date:string; hour:number; weekday:number; status:string; router:string
  ticket:string|null; feedback:boolean|null; intents:string[]; retrieval:boolean[]
  first:number|null; elapsed:number|null; tools:{name:string;status:string;ms:number;cost:number}[]
}
const props = defineProps<{ turns:TurnRow[]; limited:boolean; period:string }>()
const names:Record<string,string> = { product:'商品推荐', order_tracking:'订单物流', order_payment:'实付查询', return_policy:'退货资格', return_request:'申请退货', exchange_request:'换货', faq:'店铺政策', smalltalk:'问候', human_handoff:'人工接入', unknown:'待确认', ticket_status:'工单查询', general:'人工咨询', after_sale:'售后申请', logistics:'物流咨询', request_refund:'退款', refund_request:'退款申请', cancel_order:'取消订单', modify_address:'更改地址', dynamic_plan:'动态规划', completed:'已完成', failed:'失败', queued:'排队', running:'处理中', rules:'规则路由', model:'模型路由', fallback:'降级路由' }
const toolNames:Record<string,string> = {search_products:'搜索商品',query_order:'查询订单',create_support_ticket:'创建工单',request_refund:'申请退款',check_return_eligibility:'核对退货资格',cancel_order:'取消订单',modify_shipping_address:'修改收货地址'}
const label = (key:string) => names[key] ?? key
const weekdays = ['一','二','三','四','五','六','日']
const modal = ref<HTMLDialogElement>()
const title = ref('')
const page = ref(0)
const selected = ref<TurnRow[]>([])
function drill(name:string,rows:TurnRow[]) {
  selected.value = rows
  page.value = 0
  title.value = name
  modal.value?.showModal()
}
watch(()=>props.period,()=>modal.value?.close())
function by(day:string) { drill(day + ' · 客服回合',props.turns.filter(t=>t.date===day)) }
function breakdown(key:string,value:string) {
  drill(label(value),props.turns.filter(t=> (key==='turns' ? t.status : t.router)===value))
}
defineExpose({by,breakdown})
function group(keys:(t:TurnRow)=>string[]) {
  const groups = new Map<string,TurnRow[]>()
  for(const t of props.turns) for(const k of new Set(keys(t))) {
    if(!groups.has(k)) groups.set(k,[])
    groups.get(k)!.push(t)
  }
  return [...groups.entries()].map(([key,rows])=>({key,rows})).sort((a,b)=>b.rows.length-a.rows.length)
}
const intents = computed(()=>group(t=>t.intents))
const tickets = computed(()=>group(t=>t.ticket?[t.ticket]:[]))
const flow = computed(()=>{
  const done = props.turns.filter(t=>t.status==='completed' && !t.ticket)
  return [
    {key:'全部咨询',rows:props.turns},
    {key:'已完成且未新建工单',rows:done},
    {key:'其中顾客确认解决',rows:done.filter(t=>t.feedback===true)},
    {key:'其中顾客反馈未解决',rows:done.filter(t=>t.feedback===false)},
  ]
})
const heat = computed(()=>{
  const slots = Array.from({length:168},()=>[] as TurnRow[])
  for(const t of props.turns) slots[t.weekday*24+t.hour].push(t)
  return {slots, max:Math.max(1,...slots.map(s=>s.length))}
})
const tools = computed(()=>group(t=>t.tools.map(v=>v.name)).map(g=>{
  const calls = g.rows.flatMap(t=>t.tools.filter(v=>v.name===g.key))
  const errors = calls.filter(c=>['timeout','failed','rejected'].includes(c.status))
  return {...g,count:calls.length, error:errors.length, ms:Math.round(calls.reduce((a,c)=>a+c.ms,0)/calls.length)}
}).sort((a,b)=>b.count-a.count))
const logs = computed(()=>props.turns.flatMap(t=>t.retrieval))
const usage = computed(()=>props.turns.reduce((total,t)=>{
  if(t.usage) for(const k of Object.keys(total) as (keyof typeof total)[]) total[k]+=t.usage[k]
  return total
},{calls:0,input:0,output:0,cost:0,missing:0,priced:0}))
const cost = computed(()=>props.turns.flatMap(t=>t.tools).reduce((a,v)=>a+v.cost,0))
const rate = (n:number,d:number) => d ? (100*n/d).toFixed(1)+'%' : '—'
function percentile(rows:TurnRow[],key:'first'|'elapsed',q:number) {
  const vals = rows.flatMap(r=>r[key] == null ? [] : [r[key]]).sort((a,b)=>a-b)
  return vals.length ? vals[Math.ceil(q*vals.length)-1] : null
}
const measure = ref<'p95'|'p50'|'first'|'hit'>('p95')
const series = computed(()=>group(t=>[t.date]).sort((a,b)=>a.key.localeCompare(b.key)).map(g=>{
  const hits = g.rows.flatMap(t=>t.retrieval)
  const v = measure.value==='hit' ? (hits.length ? Math.round(hits.filter(Boolean).length*1000/hits.length)/10 : null)
    : percentile(g.rows,measure.value==='first'?'first':'elapsed',measure.value==='p95' ? .95 : .5)
  return {...g,v}
}))
const scale = computed(()=>measure.value==='hit'?100:Math.max(1,...series.value.map(s=>s.v??0)))
const fmt = (n:number|null)=>n==null?'未采集':n+(measure.value==='hit'?'%':' ms')
const panels = computed(()=>[{title:'咨询与解决',items:flow.value}, {title:'意图分布',items:intents.value}, {title:'转工单类别',items:tickets.value}])
</script>
<template>
  <section class="insights" aria-label="智能客服分析">
    <header class="split-line"><h2>智能客服分析</h2><small>点击图表查看回合与执行轨迹 · 上海时间</small></header>
    <p v-if="limited" class="notice">以下分析仅覆盖最近 5,000 个回合。顶部经营指标覆盖整个选定期间。</p>
    <p v-if="!turns.length" class="panel panel-body muted">所选日期内暂无客服回合。</p>
    <template v-else>
      <div class="group">
        <section v-for="p in panels" :key="p.title" class="panel panel-body">
          <h3>{{ p.title }}</h3>
          <p v-if="!p.items.length" class="muted">暂无记录</p>
          <button v-for="item in p.items" :key="item.key" class="button-text stat" :disabled="!item.rows.length" @click="drill(label(item.key),item.rows)">
            <span>{{ label(item.key) }}</span><b>{{ item.rows.length }}</b>
            <i :style="{width:rate(item.rows.length,turns.length)}"></i>
          </button>
        </section>
      </div>
      <small>按回合统计，意图可多选。转工单仅统计该回合新建的工单，未反馈不计入确认解决。</small>
      <div class="pair">
        <section class="panel panel-body">
          <div class="split-line"><h3>响应与检索趋势</h3>
            <select v-model="measure" aria-label="分析指标"><option value="p95">总耗时 P95</option><option value="p50">总耗时 P50</option><option value="first">首段输出 P50</option><option value="hit">检索命中率</option></select>
          </div>
          <div class="series">
            <button v-for="s in series" :key="s.key" :title="s.key+' · '+fmt(s.v)" :aria-label="s.key+' · '+fmt(s.v)" class="button-text column" @click="drill(s.key+' · '+fmt(s.v),s.rows)">
              <i :style="{height:s.v==null?'1px':'max(3px,'+(100*s.v/scale)+'%)',opacity:s.v == null ? .3 : 1}"></i>
            </button>
          </div>
          <div class="split-line"><small>{{ series[0]?.key }}</small><small>{{ series.at(-1)?.key }}</small></div>
          <small>仅展示有咨询的日期 · 峰值 {{ fmt(series.some(s=>s.v!=null) ? Math.max(...series.map(s=>s.v??0)) : null) }}</small>
          <button class="button-text stat" :disabled="!logs.length" @click="drill('检索未命中',turns.filter(t=>t.retrieval.includes(false)))">检索命中 {{ rate(logs.filter(Boolean).length,logs.length) }} · 未命中 {{ logs.filter(v=>!v).length }}/{{ logs.length }}</button>
        </section>
        <section class="panel panel-body">
          <h3>工具调用</h3><small>调用量 · 失败或拒绝占比 · 平均耗时</small>
          <p v-if="!tools.length" class="muted">暂无工具审计记录</p>
          <button v-for="t in tools" :key="t.key" class="button-text stat" @click="drill(t.key,t.rows)">
            <span>{{ toolNames[t.key] ?? t.key }}</span><b>{{ t.count }} · {{ rate(t.error,t.count) }} · {{ t.ms }} ms</b>
            <i :style="{width:rate(t.count,tools[0].count)}"></i>
          </button>
          <small>工具登记成本 {{ money(cost) }}</small>
          <p v-if="usage.calls">模型调用 {{ usage.calls }} 次 · 输入 {{ usage.input }} / 输出 {{ usage.output }} Token</p>
          <small v-if="usage.calls">{{ usage.priced ? '估算 ¥'+usage.cost.toFixed(6)+'（覆盖 '+usage.priced+' 次）' : '暂无可估算的模型费用' }} · {{ usage.missing }} 次未返回用量</small>
          <small v-else> · 暂无模型用量记录</small>
        </section>
      </div>
      <section class="panel panel-body">
        <div class="split-line"><h3>咨询时段</h3><small>颜色越深，咨询越多 · 峰值 {{ heat.max }} 次</small></div>
        <div class="heat-scroll"><div class="heat">
          <span></span><small v-for="h in 24" :key="h">{{ h-1 }}</small>
          <template v-for="(day,d) in weekdays" :key="day">
            <small>周{{ day }}</small>
            <button v-for="(bucket,h) in heat.slots.slice(d*24,d*24+24)" :key="h" class="button-text hour"
              :disabled="!bucket.length" :style="{background:'rgba(30,120,205,'+(.08+.86*bucket.length/heat.max)+')'}"
              :title="'周'+day+' '+h+' 点 · '+bucket.length+' 次'" :aria-label="'周'+day+' '+h+' 点 · '+bucket.length+' 次'"
              @click="drill('周'+day+' '+h+' 点',bucket)"></button>
          </template>
        </div></div>
      </section>
    </template>
    <dialog ref="modal" aria-label="回合明细" @click.self="modal?.close()">
      <div class="split-line"><h3>{{ title }} · {{ selected.length }} 个回合</h3><button class="button-secondary" @click="modal?.close()">关闭</button></div>
      <RouterLink v-for="t in selected.slice(page*10,page*10+10)" :key="t.id" class="turn" :to="{path:'/admin/quality',query:{id:t.id}}">
        <small>{{ t.date }} · {{ t.hour }} 时 · {{ label(t.status) }} · {{ t.elapsed == null ? '—' : t.elapsed+' ms' }}</small>
        <span>{{ t.intents.map(label).join('、') || '未标注意图' }} · {{ t.id.slice(0,8) }} ›</span>
      </RouterLink>
      <div v-if="selected.length>10" class="actions"><button :disabled="!page" @click="page--">上一页</button><button :disabled="(page+1)*10>=selected.length" @click="page++">下一页</button></div>
    </dialog>
  </section>
</template>
<style scoped>
.insights,.group,.pair { display:grid; gap:.85rem; min-width:0 }
.group { grid-template-columns:repeat(3,minmax(0,1fr)) }
.pair { grid-template-columns:repeat(2,minmax(0,1fr)) }
.insights h2 { font-size:1.18rem }
.insights h3 { font-size:1rem; margin-bottom:.45rem }
.insights small { color:var(--muted); font-size:.76rem }
.insights .split-line { flex-wrap:wrap }
.insights .panel { min-width:0; padding:1rem }
.group .panel { max-height:20rem; overflow:auto }
.insights .panel button.stat.button-text { width:100%; display:flex; justify-content:space-between; flex-wrap:wrap; padding:.45rem .3rem; row-gap:.18rem; font-size:.8rem; text-align:left; background:none; border:0; box-shadow:none; height:auto; white-space:normal; overflow-wrap:anywhere; border-radius:.5rem }
.insights .panel button.stat.button-text:hover,.turn:hover { background:var(--tint-soft) }
.stat i { height:5px; background:linear-gradient(90deg,var(--chart-blue),var(--chart-teal)); border-radius:5px }
.insights .panel button.stat.button-text::after { content:''; position:static; flex-basis:100%; order:1; height:0 }
.stat i { order:2 }
.series { display:flex; gap:2px; height:9rem; border-bottom:1px solid var(--stroke); margin:.8rem 0 .35rem; align-items:end }
.insights .series .column { flex:1; height:100%; min-width:0; padding:0; display:flex; align-items:end; background:none; box-shadow:none; border:none }
.column i { background:linear-gradient(var(--chart-blue),var(--chart-blue-dark)); width:100%; border-radius:4px 4px 0 0 }
.heat-scroll { overflow:auto }
.heat { display:grid; gap:4px; grid-template-columns:2rem repeat(24,minmax(18px,1fr)); min-width:590px; text-align:center; margin-top:.6rem }
.insights .heat .hour { padding:0; border:0; box-shadow:none; min-height:1.45rem; height:1.45rem; border-radius:5px; min-width:0 }
.insights select { width:auto; font-size:.8rem }
dialog { margin:auto; width:min(94vw,38rem); max-height:82dvh; background:var(--surface-float); border:1px solid var(--stroke); border-radius:1.4rem; color:var(--ink); padding:1.3rem }
dialog::backdrop { background:var(--backdrop-scrim); backdrop-filter:blur(8px) }
.turn { display:grid; gap:.22rem; padding:.75rem; font-size:.86rem; border-bottom:1px solid var(--line); text-decoration:none; color:var(--brand-deep) }
@media(max-width:1050px){.group,.pair { grid-template-columns:minmax(0,1fr) }}
</style>
