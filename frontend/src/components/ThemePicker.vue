<script setup lang="ts">
import { PhSun, PhMoonStars, PhMonitor } from '@phosphor-icons/vue'
import { appearance, chooseTheme } from '../experience'
const modes = { system:'跟随系统', light:'浅色模式', dark:'深色模式' }
</script>
<template>
  <label class="theme-picker" :title="'外观 · '+modes[appearance]">
    <component :is="appearance === 'system' ? PhMonitor : appearance === 'dark' ? PhMoonStars : PhSun" :size="19" weight="duotone" aria-hidden="true"/>
    <select aria-label="切换外观" :value="appearance" @change="chooseTheme(($event.target as HTMLSelectElement).value)">
      <option v-for="(name,key) in modes" :key="key" :value="key">{{ name }}</option>
    </select>
  </label>
</template>
