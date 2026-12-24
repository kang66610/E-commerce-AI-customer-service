<script setup lang="ts">
import { ref, watch, onMounted, onUnmounted } from 'vue'
import { PhCheckCircle, PhWarningCircle, PhX } from '@phosphor-icons/vue'
import { notices, dismiss, confirmation, finishConfirm, pendingWrites, offline, notify } from '../experience'
import { router } from '../router'
const dialog = ref<HTMLDialogElement>()
watch(confirmation, value => {
  if (value) dialog.value?.showModal()
  else dialog.value?.close()
}, {flush:'post'})
function connection() {
  offline.value = !navigator.onLine
  if (!offline.value) notify('网络已恢复')
}
const removeHook = router.afterEach((to,from,failure)=>{
  if (failure || from.path===to.path) return
  finishConfirm(false)
  if (to.name==='customer-chat' && from.name===to.name) return
  requestAnimationFrame(()=>{
    if (matchMedia('(prefers-reduced-motion: reduce)').matches) return
    document.querySelector('main')?.animate([{opacity:.55,translate:'0 5px'},{opacity:1,translate:'0 0'}],{duration:190,easing:'ease-out'})
  })
})
onMounted(()=>{
  window.addEventListener('online',connection)
  window.addEventListener('offline',connection)
})
onUnmounted(()=>{
  window.removeEventListener('online',connection)
  window.removeEventListener('offline',connection)
  removeHook()
  finishConfirm(false)
})
</script>
<template>
  <Teleport to="body">
    <div v-if="pendingWrites" class="saving-line" aria-label="正在提交" role="progressbar"></div>
    <div class="toast-stack" aria-live="polite" aria-relevant="additions">
      <div v-if="offline" class="glass-toast problem">网络已断开，请检查连接后重试。</div>
      <TransitionGroup name="toast">
        <div v-for="n in notices" :key="n.id" class="glass-toast" :class="{problem:n.error}">
          <component :is="n.error ? PhWarningCircle : PhCheckCircle" weight="duotone" :size="21" aria-hidden="true"/>
          <span>{{ n.text }}</span>
          <button type="button" aria-label="关闭提示" @click="dismiss(n.id)"><PhX :size="15"/></button>
        </div>
      </TransitionGroup>
    </div>
    <dialog ref="dialog" class="glass-confirm" aria-labelledby="confirm-title" aria-describedby="confirm-info" @cancel.prevent="finishConfirm(false)" @click.self="finishConfirm(false)">
      <div v-if="confirmation">
        <h2 id="confirm-title">{{ confirmation.title }}</h2>
        <p id="confirm-info">{{ confirmation.detail }}</p>
        <div class="actions">
          <button type="button" class="button-secondary" autofocus @click="finishConfirm(false)">{{ confirmation.cancel || '取消' }}</button>
          <button type="button" :class="{'danger-button':confirmation.danger}" @click="finishConfirm(true)">{{ confirmation.action }}</button>
        </div>
      </div>
    </dialog>
  </Teleport>
</template>
