<script setup lang="ts">
import ThemePicker from "../components/ThemePicker.vue"
import { onMounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { PhHeadset, PhMagnifyingGlass, PhPackage, PhSignOut, PhUser, PhX } from '@phosphor-icons/vue'
import GlassLens from '../components/GlassLens.vue'
import { vGlassTrack } from '../glass/track'
import { api } from '../api'
import { signOut, user } from '../session'
import type { CategoryCount } from '../store'
import { messageFor } from '../workspace'

const route = useRoute()
const router = useRouter()
const categories = ref<CategoryCount[]>([])
const query = ref('')
const searchBox = ref<HTMLInputElement>()
const busy = ref(false)
const error = ref('')

onMounted(async () => {
  try {
    categories.value = (await api<{ items: CategoryCount[] }>('/store/categories')).items
  } catch (reason) {
    error.value = messageFor(reason)
  }
})

watch(() => route.query.q, (value) => { query.value = typeof value === 'string' ? value : '' }, { immediate: true })

function submitSearch() {
  const term = query.value.trim()
  void router.push({ path: '/products', query: term ? { q: term } : {} })
}

function clearSearch() {
  query.value = ''
  searchBox.value?.focus()
  if (route.path === '/products' && typeof route.query.q === 'string') {
    const { q: _dropped, ...remaining } = route.query
    void router.replace({ path: '/products', query: remaining })
  }
}

async function logout() {
  busy.value = true
  try {
    await signOut()
    await router.replace('/login')
  } catch (reason) { error.value = messageFor(reason) } finally {
    busy.value = false
  }
}
</script>

<template>
  <div class="store-shell">
    <div class="store-utility">
      <div class="store-inner utility-inner">
        <p>千姬商城 · 正品保障 · 7 天无忧退货</p>
        <span v-if="user">你好，{{ user.display_name }}</span>
      </div>
    </div>

    <div class="store-sticky">
      <header class="store-header">
        <div class="store-inner header-inner">
          <RouterLink class="wordmark store-wordmark" to="/">
            <span class="brand-mark" aria-hidden="true">千</span>
            <span>千姬商城<small>QIANJI RETAIL</small></span>
          </RouterLink>
          <ThemePicker />
          <form class="store-search" role="search" @submit.prevent="submitSearch">
            <label class="sr-only" for="store-search-input">搜索全部商品</label>
            <PhMagnifyingGlass :size="20" aria-hidden="true" />
            <input id="store-search-input" ref="searchBox" v-model="query" placeholder="搜索商品、品类或 SKU" />
            <Transition name="drop">
              <button v-if="query" type="button" class="clear-search" aria-label="清空搜索" @click="clearSearch">
                <PhX :size="14" weight="bold" aria-hidden="true" />
              </button>
            </Transition>
            <button type="submit" class="lens-host" aria-label="搜索全部商品"><GlassLens />搜索</button>
          </form>
          <nav class="account-actions" aria-label="账户与帮助">
            <RouterLink v-if="!user" class="link-button lens-host" to="/login">
              <GlassLens /><PhUser :size="17" aria-hidden="true" />登录
            </RouterLink>
            <RouterLink class="link-button button-secondary lens-host" to="/customer">
              <GlassLens /><PhPackage :size="18" aria-hidden="true" />我的订单
            </RouterLink>
            <RouterLink class="link-button button-secondary lens-host" to="/customer/chat"
              :class="{ 'current-action': route.name === 'customer-chat' }">
              <GlassLens /><PhHeadset :size="18" aria-hidden="true" />在线客服
            </RouterLink>
            <button v-if="user" class="button-secondary lens-host" :disabled="busy" @click="logout">
              <GlassLens /><PhSignOut :size="17" aria-hidden="true" />退出登录
            </button>
          </nav>
        </div>
      </header>
      <nav class="store-nav" aria-label="商城分类">
        <div v-glass-track class="store-inner nav-inner glass-track">
          <RouterLink to="/" exact-active-class="current">首页</RouterLink>
          <RouterLink to="/products" :class="{ current: route.path === '/products' && !route.query.category }">商品目录</RouterLink>
          <RouterLink v-for="item in categories" :key="item.category" :to="{ path: '/products', query: { category: item.category } }"
            :class="{ current: route.path === '/products' && route.query.category === item.category }">
            {{ item.category }}<small>{{ item.count }}</small>
          </RouterLink>
          <RouterLink to="/customer/help" active-class="current">帮助中心</RouterLink>
          <RouterLink v-if="user?.role === 'customer'" to="/customer/preferences" active-class="current">个性化偏好</RouterLink>
        </div>
      </nav>
    </div>

    <p v-if="error" class="error store-inner store-error" role="alert">{{ error }}</p>
    <main class="store-main">
      <RouterView />
    </main>
  </div>

  <footer class="store-footer">
    <div class="store-inner footer-grid">
      <div class="footer-brand">
        <RouterLink class="wordmark" to="/">
          <span class="brand-mark" aria-hidden="true">千</span>
          <span>千姬商城<small>QIANJI RETAIL</small></span>
        </RouterLink>
        <p>精选数码与生活好物，正品保障，售后无忧。</p>
      </div>
      <div>
        <h4>逛商城</h4>
        <RouterLink to="/products">全部商品</RouterLink>
        <RouterLink to="/products?category=手表">智能手表</RouterLink>
        <RouterLink to="/products?category=耳机">降噪耳机</RouterLink>
        <RouterLink to="/products?category=键盘">桌面外设</RouterLink>
      </div>
      <div>
        <h4>服务</h4>
        <RouterLink to="/customer">我的订单</RouterLink>
        <RouterLink to="/customer/chat">在线客服</RouterLink>
        <RouterLink to="/customer/help">帮助中心</RouterLink>
        <RouterLink to="/customer/help">退货政策</RouterLink>
      </div>
      <div>
        <h4>关于千姬</h4>
        <span>正品保障</span>
        <span>7 天无忧退货</span>
      </div>
    </div>
    <div class="store-inner footer-bottom">
      <span>© 2026 千姬商城</span>
    </div>
  </footer>
</template>
