<script setup lang="ts">
import GlassLens from './GlassLens.vue'
</script>

<template>
  <div class="glass-scene" aria-hidden="true">
    <div class="water-ridge"></div>
    <div class="water-ridge water-ridge-back"></div>
    <div class="bubble-pair">
      <div class="bubble-back"><GlassLens :radius="36" /></div>
      <div class="bubble-front">
        <GlassLens :radius="52" />
        <i></i><i></i><i></i>
      </div>
      <div class="bubble-bead"><GlassLens /></div>
    </div>
  </div>
</template>
