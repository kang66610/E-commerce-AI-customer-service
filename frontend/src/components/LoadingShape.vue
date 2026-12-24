<script setup lang="ts">
defineProps<{ kind?:'catalog'|'chat'|'dashboard'|'rows'|'detail'; label:string }>()
</script>
<template>
  <div class="loading-shape" :data-kind="kind || 'rows'" role="status">
    <span class="sr-only">{{ label }}</span>
    <div v-for="i in (kind==='dashboard'?6:kind==='catalog'?4:kind==='detail'?1:3)" :key="i" aria-hidden="true">
      <i></i><i></i><i></i>
    </div>
  </div>
</template>
