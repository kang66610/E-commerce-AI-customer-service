import { createApp } from 'vue'
import { RouterView } from 'vue-router'
import { router } from './router'
import './style.css'
import './glass/liquid.css'
import { installGlassMotion } from './glass/motion'

createApp(RouterView).use(router).mount('#app')
const disposeGlass = installGlassMotion()
if (import.meta.hot) import.meta.hot.dispose(disposeGlass)
