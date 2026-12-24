<script setup lang="ts">
import ThemePicker from "../components/ThemePicker.vue"
import { ref } from 'vue'
import { useRouter } from 'vue-router'
import { PhArrowRight, PhEye, PhEyeSlash } from '@phosphor-icons/vue'
import GlassScene from '../components/GlassScene.vue'
import GlassLens from '../components/GlassLens.vue'
import { roleHome, signIn } from '../session'

const router = useRouter()
const loginName = ref('')
const password = ref('')
const showPassword = ref(false)
const busy = ref(false)
const error = ref('')

async function submit() {
  if (busy.value) return
  busy.value = true
  error.value = ''
  try {
    const user = await signIn(loginName.value.trim(), password.value)
    const chat = router.currentRoute.value.query.chat
    const resume = user.role === 'customer' && typeof chat === 'string' && /^\/customer\/chat(?:\?|$)/.test(chat)
    await router.replace(resume ? chat : roleHome[user.role])
  } catch (reason) {
    error.value = reason instanceof Error ? reason.message : '登录失败，请稍后再试。'
  } finally {
    busy.value = false
  }
}
</script>

<template>
  <main class="auth-shell">
    <GlassScene />
    <aside class="auth-brand">
      <RouterLink class="wordmark" to="/">
        <span class="brand-mark" aria-hidden="true">千</span>
        <span>千姬商城<small>QIANJI RETAIL</small></span>
      </RouterLink>
      <div class="auth-copy">
        <h2>订单与客户服务</h2>
        <p>查看订单进度、店铺政策，或进入运营工作台。</p>
      </div>
    </aside>

    <section class="auth-panel" aria-labelledby="sign-in-title">
      <div class="auth-form-wrap">
        <div class="split-line"><h1 id="sign-in-title">欢迎回来</h1><ThemePicker /></div>
        <p class="login-sub">使用店铺账号继续访问。</p>
        <form class="login-form" @submit.prevent="submit">
          <label for="account-name">账号</label>
          <input id="account-name" v-model="loginName" maxlength="64" autocomplete="username" required />
          <label for="account-password">密码</label>
          <div class="password-field">
            <input id="account-password" v-model="password" :type="showPassword ? 'text' : 'password'" maxlength="128"
              autocomplete="current-password" required />
            <button class="button-text" type="button" :aria-label="showPassword ? '隐藏输入内容' : '显示输入内容'" :aria-pressed="showPassword" @click="showPassword = !showPassword">
              <component :is="showPassword ? PhEyeSlash : PhEye" :size="19" aria-hidden="true" />
            </button>
          </div>
          <p v-if="error" class="error" role="alert">{{ error }}</p>
          <button type="submit" class="lens-host login-submit" :disabled="busy" :aria-busy="busy">
            <GlassLens />
            <Transition name="swap" mode="out-in"><span :key="String(busy)">{{ busy ? '正在登录…' : '登录' }}</span></Transition>
            <span class="action-drop"><PhArrowRight :size="18" weight="bold" aria-hidden="true" /></span>
          </button>
        </form>
        <RouterLink class="auth-back" to="/">← 返回服务台</RouterLink>
      </div>
    </section>
  </main>
</template>
