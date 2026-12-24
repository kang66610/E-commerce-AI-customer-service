import { ref, shallowRef } from 'vue'

type Mode = 'light' | 'dark' | 'system'
const key = 'qianji.appearance'
const media = matchMedia('(prefers-color-scheme: dark)')
export const appearance = ref<Mode>('system')
function renderTheme() {
  const dark = appearance.value === 'dark' || (appearance.value === 'system' && media.matches)
  document.documentElement.dataset.theme = dark ? 'dark' : 'light'
  document.querySelector('meta[name="theme-color"]')?.setAttribute('content', dark ? '#101f33' : '#e9f2f8')
}
export function chooseTheme(value:string, persist = true) {
  appearance.value = value === 'dark' || value === 'light' ? value : 'system'
  renderTheme()
  if (persist) {
    try { localStorage.setItem(key,appearance.value) } catch { /* Private browsing can disable storage. */ }
  }
}
function syncTheme(event:StorageEvent) {
  if (event.key === key || event.key === null) chooseTheme(event.newValue || 'system',false)
}
try { chooseTheme(localStorage.getItem(key) || 'system',false) } catch { renderTheme() }
media.addEventListener('change',renderTheme)
window.addEventListener('storage',syncTheme)
if (import.meta.hot) import.meta.hot.dispose(()=>{
  media.removeEventListener('change',renderTheme)
  window.removeEventListener('storage',syncTheme)
})

export const offline = ref(!navigator.onLine)
export const pendingWrites = ref(0)
export const notices = ref<{ id:number; text:string; error:boolean }[]>([])
let nextId = 0
export function dismiss(id:number) {
  notices.value = notices.value.filter(n=>n.id!==id)
}
export function notify(text:string,error=false) {
  const id = ++nextId
  notices.value = [...notices.value.filter(n=>n.text!==text).slice(-2),{id,text,error}]
  window.setTimeout(()=>dismiss(id),error ? 5000 : 2800)
}

type Confirm = { title:string; detail:string; action:string; danger?:boolean; cancel?:string }
export const confirmation = shallowRef<Confirm|null>(null)
let resolveConfirmation: ((ok:boolean)=>void) | undefined
export function askConfirm(options:Confirm) {
  if (confirmation.value) return Promise.resolve(false)
  confirmation.value = options
  return new Promise<boolean>(resolve=>{resolveConfirmation = resolve})
}
export function finishConfirm(ok:boolean) {
  confirmation.value = null
  resolveConfirmation?.(ok)
  resolveConfirmation = undefined
}
