<script setup lang="ts">
import { ref } from 'vue'
defineProps<{ src: string; alt: string }>()
const dialog = ref<HTMLDialogElement>()
const zoom = ref(false)
const opened = ref(false)
</script>
<template>
  <button class="photo-trigger" type="button" :aria-label="'预览' + alt" @click="opened = true; dialog?.showModal()">
    <img class="chat-photo" :src="src" :alt="alt" loading="lazy" />
  </button>
  <dialog ref="dialog" aria-label="图片预览" @close="zoom = false; opened = false" @click.self="dialog?.close()">
    <div class="actions">
      <button type="button" class="button-secondary" @click="zoom = !zoom">{{ zoom ? '适应窗口' : '放大' }}</button>
      <button type="button" @click="dialog?.close()">关闭预览</button>
    </div>
    <div v-if="opened" class="viewport"><img :src="src" :alt="alt" :class="{ zoom }" @click="zoom = !zoom" /></div>
  </dialog>
</template>
<style scoped>
button.photo-trigger { display:block; background:none; padding:0; border:0; box-shadow:none; cursor:zoom-in; max-width:100%; width:fit-content; height:auto; min-height:0 }
dialog { margin:auto; border:1px solid var(--stroke); border-radius:1.3rem; background:var(--surface-float); padding:1rem; width:min(52rem,95vw) }
dialog::backdrop { background:var(--backdrop-scrim); backdrop-filter:blur(8px) }
.actions { justify-content:end; margin-bottom:.8rem }
.viewport { overflow:auto; max-height:70dvh; border-radius:.8rem }
.viewport img { display:block; margin:auto; max-width:100%; max-height:70dvh; cursor:zoom-in }
.viewport .zoom { width:200%; max-width:none; max-height:none; cursor:zoom-out }
</style>
