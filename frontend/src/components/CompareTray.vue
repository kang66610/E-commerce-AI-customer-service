<script setup lang="ts">
import { computed, ref, shallowRef } from 'vue'
import { api } from '../api'
import type { ProductBlock } from '../chat'
import type { StoreProduct } from '../store'
import { money } from '../workspace'
import ProductArt from './ProductArt.vue'

const props = defineProps<{ items: ProductBlock[]; locked: boolean }>()
const emit = defineEmits<{ remove:[item: ProductBlock]; clear:[]; ask:[item:ProductBlock] }>()
const modal = ref<HTMLDialogElement>()
const data = shallowRef<Record<string, StoreProduct>>({})
const loading = ref(false)
const differences = ref(false)
let generation = 0
const rows = computed(() => {
  const fields = [...new Set(Object.values(data.value).flatMap(p => Object.keys(p.attributes)))]
  const columns = props.items.map(p => data.value[p.sku])
  return [
    { label:'价格', values:columns.map(p => p && money(p.price_cents)) },
    { label:'库存', values:columns.map(p => p && (p.in_stock ? '有库存' : '缺货')) },
    { label:'品牌', values:columns.map(p => p?.brand) },
    ...fields.map(key => ({label:key, values:columns.map(p => p?.attributes[key])})),
  ].filter(r => !differences.value || new Set(r.values).size > 1)
})
async function open() {
  if (!modal.value?.open) modal.value?.showModal()
  const current = ++generation
  loading.value = true
  const values = await Promise.all(props.items.map(async item => {
    try { return (await api<{product: StoreProduct}>('/store/products/' + encodeURIComponent(item.sku))).product }
    catch { return null }
  }))
  if (current !== generation) return
  data.value = Object.fromEntries(values.filter((p):p is StoreProduct => !!p).map(p=>[p.sku,p]))
  loading.value = false
}
</script>
<template>
  <div class="tray">
    <button v-for="p in items" :key="p.sku" type="button" class="button-text" :aria-label="'移除对比 ' + p.name" @click="emit('remove',p)">{{ p.name }} ×</button>
    <button type="button" class="button-secondary" :disabled="items.length < 2" @click="open">对比 {{ items.length }}/3</button>
    <button type="button" class="button-text" @click="emit('clear')">清空</button>
  </div>
  <dialog ref="modal" aria-label="商品对比" @click.self="modal?.close()">
    <div class="split-line"><h2>商品对比</h2><button type="button" class="button-secondary" @click="modal?.close()">关闭对比</button></div>
    <p v-if="loading" role="status">正在核对商品参数…</p>
    <template v-else>
      <div class="split-line"><small>按当前商品资料展示，横线代表未提供。</small><label><input type="checkbox" v-model="differences" />只看差异</label></div>
      <p v-if="items.some(p => !data[p.sku])" role="alert">部分商品资料不可用 <button type="button" class="button-text" @click="open">重试</button></p>
      <div class="table-scroll"><table>
        <thead><tr><th>商品</th><th v-for="p in items" :key="p.sku"><ProductArt :sku="p.sku" :category="p.category" />{{ p.name }}<small>{{ p.sku }}</small></th></tr></thead>
        <tbody>
          <tr v-for="r in rows" :key="r.label"><th>{{ r.label }}</th><td v-for="(value,i) in r.values" :key="i">{{ value ?? '—' }}</td></tr>
          <tr v-if="!rows.length"><td :colspan="items.length+1">已提供的参数相同</td></tr>
          <tr><th>操作</th><td v-for="p in items" :key="p.sku"><button type="button" class="button-secondary" :disabled="locked || !data[p.sku]" @click="emit('ask',{...p,...data[p.sku]}); modal?.close()">咨询这款</button></td></tr>
        </tbody>
      </table></div>
    </template>
  </dialog>
</template>
<style scoped>
.tray { display:flex; gap:.35rem; align-items:center; overflow:auto; padding:.2rem }
.tray button { flex:none; font-size:.78rem }
dialog { margin:auto; width:min(50rem,96vw); max-height:88dvh; padding:1.2rem; border:1px solid var(--stroke); border-radius:1.5rem; color:var(--ink); background:var(--surface-float); box-shadow:var(--shadow-lg) }
dialog::backdrop { background:var(--backdrop-scrim); backdrop-filter:blur(9px) }
dialog .split-line { margin-bottom:1rem; flex-wrap:wrap }
label { display:flex; gap:.3rem; align-items:center; font-size:.82rem }
input { width:auto }
th small { display:block; margin-top:.28rem; color:var(--muted); font-size:.7rem }
table th { text-transform:none; letter-spacing:normal }
dialog input[type=checkbox] { height:1rem; min-height:0; width:1rem; padding:0; border-radius:.25rem }
th,td { white-space:normal; min-width:8.5rem; max-width:14rem; overflow-wrap:anywhere; padding:.75rem }
th:first-child { min-width:4rem; position:sticky; left:0; z-index:1; background:var(--surface-muted) }
th :deep(.product-art) { width:3.2rem; height:3.2rem; min-height:0; border-radius:1rem; margin-bottom:.5rem }
th :deep(.product-art-glyph) { font-size:1.75rem; width:100%; height:100% }
@media(max-width:540px) {
  dialog { padding:.8rem }
  dialog .table-scroll table { min-width:0; width:100%; table-layout:fixed }
  dialog table :is(td,th) { min-width:0; white-space:normal; padding:.5rem .2rem; text-align:center; font-size:.72rem; overflow-wrap:anywhere }
  dialog table th:first-child { width:2.6rem; position:static }
  dialog th small { font-size:.63rem }
  dialog table td button { padding:.3rem; font-size:.7rem; white-space:normal; height:auto; max-width:100% }
  dialog th :deep(.product-art) { margin:.2rem auto .4rem; width:2.6rem; height:2.6rem }
  .tray { display:grid; grid-template-columns:repeat(3,minmax(0,1fr)); gap:.25rem }
  .tray button { overflow:hidden; text-overflow:ellipsis; max-width:100%; min-width:0; display:block; white-space:nowrap; padding-inline:.3rem }
  .tray button.button-secondary { grid-row:2; grid-column:1/3 }
  .tray button:last-child { grid-row:2; grid-column:3 }
}
</style>
