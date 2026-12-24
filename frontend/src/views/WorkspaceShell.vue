<script setup lang="ts">
import ThemePicker from "../components/ThemePicker.vue"
import { computed, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { PhActivity, PhBookOpen, PhChartLineUp, PhHeadset, PhPackage, PhSignOut, PhTruck } from '@phosphor-icons/vue'
import { vGlassTrack } from '../glass/track'
import { roleHome, roleName, signOut, user } from '../session'
import { messageFor } from '../workspace'

const route = useRoute()
const router = useRouter()
const busy = ref(false)
const error = ref('')
const workLinks = [
  { to: '/admin/analytics', title: '数据看板', icon: PhChartLineUp },
  { to: '/admin/quality', title: '客服质量', icon: PhActivity },
  { to: '/admin', title: '商品管理', icon: PhPackage },
  { to: '/admin/orders', title: '订单与物流', icon: PhTruck },
  { to: '/admin/knowledge', title: 'FAQ 与政策', icon: PhBookOpen },
]
const staff = { to: '/staff', title: '客服工作台', icon: PhHeadset }
const links = computed(() => user.value?.role === 'admin' ? [...workLinks, staff] : [staff])

async function logout() {
  busy.value = true
  error.value = ''
  try {
    await signOut()
    await router.replace('/login')
  } catch (reason) {
    error.value = messageFor(reason)
  } finally {
    busy.value = false
  }
}
</script>

<template>
  <div class="app-shell">
    <aside class="app-sidebar">
      <RouterLink class="wordmark" :to="user ? roleHome[user.role] : '/login'">
        <span class="brand-mark" aria-hidden="true">千</span>
        <span>千姬商城<small>{{ user?.role === 'customer' ? '顾客服务' : '运营工作台' }}</small></span>
      </RouterLink>
      <p class="nav-label">工作区</p>
      <nav v-glass-track class="sidebar-nav glass-track" aria-label="工作区导航">
        <RouterLink v-for="item in links" :key="item.to" :to="item.to" :class="{ current: route.path === item.to || (item.to === '/customer/chat' && route.name === 'customer-chat') }">
          <component :is="item.icon" :size="21" weight="duotone" aria-hidden="true" /><span>{{ item.title }}</span>
        </RouterLink>
      </nav>
      <div v-if="user" class="sidebar-profile">
        <span class="avatar" aria-hidden="true">{{ user.display_name.at(-1) }}</span>
        <span><strong>{{ user.display_name }}</strong><small>{{ roleName[user.role] }}</small></span>
      </div>
    </aside>
    <div class="app-content">
      <header class="app-topbar">
        <p class="breadcrumb">{{ route.meta.section }} <span aria-hidden="true">/</span> {{ route.meta.label }}</p>
        <div class="topbar-actions">
          <ThemePicker />
          <span v-if="user" class="topbar-meta">{{ roleName[user.role] }}</span>
          <button class="button-text" :disabled="busy" @click="logout"><PhSignOut :size="18" aria-hidden="true" />退出登录</button>
        </div>
      </header>
      <main class="workspace">
        <p v-if="error" role="alert" class="error">{{ error }}</p>
        <RouterView />
      </main>
    </div>
  </div>
</template>
