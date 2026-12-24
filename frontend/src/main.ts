import { createApp, h } from 'vue'
import { RouterView } from 'vue-router'
import { router } from './router'
import './style.css'
import './glass/liquid.css'
import './glass/experience.css'
import ExperienceHost from './components/ExperienceHost.vue'
import { installGlassMotion } from './glass/motion'

createApp({ render: () => [h(RouterView), h(ExperienceHost)] }).use(router).mount('#app')
const disposeGlass = installGlassMotion()
if (import.meta.hot) import.meta.hot.dispose(disposeGlass)
