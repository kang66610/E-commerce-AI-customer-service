<script setup lang="ts">
import { PhMagnifyingGlass, PhPackage } from '@phosphor-icons/vue'
defineProps<{ text:string; reset?:boolean }>()
defineEmits<{reset:[]}>()
</script>
<template>
  <div class="empty-result">
    <component :is="reset ? PhMagnifyingGlass : PhPackage" :size="38" weight="duotone" aria-hidden="true" />
    <p>{{ text }}</p>
    <button v-if="reset" type="button" class="button-secondary" @click="$emit('reset')">清除筛选</button>
    <slot/>
  </div>
</template>
