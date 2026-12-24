import { createRouter, createWebHistory } from 'vue-router'
import { clearSession, restoreSession, roleHome, user, type Role } from './session'
import LoginView from './views/LoginView.vue'
import StoreShell from './views/StoreShell.vue'
import WorkspaceShell from './views/WorkspaceShell.vue'

export const router = createRouter({
  history: createWebHistory(),
  routes: [
    { path: '/login', component: LoginView },
    { path: '/', component: StoreShell, children: [
      { path: '', name: 'store-home', component: () => import('./views/ServiceDeskView.vue'), meta: { store: true, section: '千姬服务台', label: '首页' } },
      { path: 'products', name: 'store-products', component: () => import('./views/ProductListView.vue'), meta: { store: true, section: '千姬商城', label: '商品目录' } },
      { path: 'products/:sku', name: 'store-product', component: () => import('./views/ProductDetailView.vue'), meta: { store: true, section: '千姬商城', label: '商品详情' } },
      { path: 'customer', component: () => import('./views/CustomerOrdersView.vue'), meta: { roles: ['customer'], section: '我的', label: '我的订单' } },
      { path: 'customer/chat/:conversationId?', name: 'customer-chat', component: () => import('./views/ChatView.vue'), meta: { roles: ['customer'], section: '我的', label: '在线客服' } },
      { path: 'customer/help', component: () => import('./views/HelpView.vue'), meta: { roles: ['customer'], section: '我的', label: '帮助中心' } },
      { path: 'customer/preferences', component: () => import('./views/CustomerPreferencesView.vue'), meta: { roles: ['customer'], section: '我的', label: '个性化偏好' } },
      { path: 'customer/products', redirect: '/products' },
    ] },
    { path: '/staff', component: WorkspaceShell, children: [
      { path: '', component: () => import('./views/StaffView.vue'), meta: { roles: ['staff', 'admin'], section: '客服', label: '工作台' } },
    ] },
    { path: '/admin', component: WorkspaceShell, children: [
      { path: '', component: () => import('./views/ProductsView.vue'), props: { admin: true }, meta: { roles: ['admin'], section: '商品', label: '目录与库存' } },
      { path: 'orders', component: () => import('./views/AdminOrdersView.vue'), meta: { roles: ['admin'], section: '履约', label: '订单与物流' } },
      { path: 'knowledge', component: () => import('./views/KnowledgeView.vue'), meta: { roles: ['admin'], section: '知识库', label: 'FAQ 与政策' } },
      { path: 'quality', component: () => import('./views/QualityView.vue'), meta: { roles: ['admin'], section: '数据', label: '客服质量' } },
      { path: 'analytics', component: () => import('./views/AnalyticsView.vue'), meta: { roles: ['admin'], section: '数据', label: '经营数据看板' } },
    ] },
    { path: '/:pathMatch(.*)*', redirect: '/' },
  ],
  scrollBehavior(to, from, savedPosition) {
    // Vue Router 在 DOM 更新后调用此钩子，快速切页时只处理最终目标。
    if (to !== router.currentRoute.value) return false
    const shell = document.querySelector<HTMLElement>('.store-shell')
    if (shell) {
      // 历史导航时，为尚未渲染的列表预留可滚动的高度。
      if (savedPosition?.top) shell.style.setProperty('--restore-y', `${savedPosition.top}px`)
      else shell.style.removeProperty('--restore-y')
    }
    if (savedPosition) return savedPosition
    if (to.hash) return { el: to.hash }
    const newCatalog = to.name === 'store-products' &&
      (to.query.category !== from.query.category || to.query.q !== from.query.q)
    if (to.path === from.path && !newCatalog) return false
    return { top: 0, left: 0, behavior: 'instant' }
  },
})

router.beforeEach(async (to) => {
  await restoreSession()
  const roles = to.meta.roles as Role[] | undefined
  if (to.path === '/login') {
    return user.value ? roleHome[user.value.role] : true
  }
  if (to.meta.store && user.value && user.value.role !== 'customer') {
    return roleHome[user.value.role]
  }
  if (!user.value) return roles ? { path: '/login', query: to.name === 'customer-chat' ? { chat: to.fullPath } : {} } : true
  if (roles && !roles.includes(user.value.role)) return roleHome[user.value.role]
  return true
})

window.addEventListener('session-expired', () => {
  clearSession()
  void router.replace('/login')
})
