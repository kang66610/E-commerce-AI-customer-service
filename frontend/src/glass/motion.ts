import { HOVER_X, HOVER_Y, PRESS, stepSpring } from './physics'

const controls = 'button:not(:disabled), a.button-text, a.button-secondary, .link-button, .service-shortcut, .section-heading a, .auth-back'
const reduced = window.matchMedia('(prefers-reduced-motion: reduce)')

function control(target: EventTarget | null) {
  return target instanceof Element ? target.closest<HTMLElement>(controls) : null
}

function createMotion() {
  return { x: { x: 1, v: 0 }, y: { x: 1, v: 0 }, press: { x: 0, v: 0 } }
}

export function installGlassMotion() {
  const active = new Map<HTMLElement, ReturnType<typeof createMotion>>()
  const controller = new AbortController()
  const options = { passive: true, signal: controller.signal }
  let hovered: HTMLElement | null = null
  let pressed: HTMLElement | null = null
  let frame = 0
  let last = 0

  function tick(time: number) {
    const dt = Math.min((time - last) / 1000, .05)
    last = time
    let moving = false
    for (const [element, spring] of active) {
      const over = element === hovered
      const down = element === pressed
      const xMoving = stepSpring(spring.x, over ? 1.026 : 1, HOVER_X.omega, HOVER_X.zeta, dt)
      const yMoving = stepSpring(spring.y, over ? 1.046 : 1, HOVER_Y.omega, HOVER_Y.zeta, dt)
      const pressing = stepSpring(spring.press, down ? 1 : 0, PRESS.omega, PRESS.zeta, dt)
      const animating = xMoving || yMoving || pressing
      if (!element.isConnected || reduced.matches || (!animating && !over && !down)) {
        element.style.removeProperty('scale')
        active.delete(element)
        continue
      }
      const amount = spring.press.x
      element.style.scale = `${spring.x.x + amount * .026} ${spring.y.x - amount * .075}`
      moving ||= animating
    }
    frame = moving ? requestAnimationFrame(tick) : 0
  }

  function wake(element?: HTMLElement | null) {
    if (element && !active.has(element)) active.set(element, createMotion())
    if (!frame && active.size) {
      last = performance.now()
      frame = requestAnimationFrame(tick)
    }
  }

  function release() {
    pressed = null
    wake()
  }

  document.addEventListener('pointermove', event => {
    if (reduced.matches || event.pointerType === 'touch') return
    const element = control(event.target)
    if (hovered !== element) {
      hovered = element
      wake(element)
    }
    if (!element) return
    const bounds = element.getBoundingClientRect()
    element.style.setProperty('--shine-x', `${event.clientX - bounds.left}px`)
    element.style.setProperty('--shine-y', `${event.clientY - bounds.top}px`)
  }, options)
  document.addEventListener('pointerdown', event => {
    if (reduced.matches || event.button !== 0) return
    pressed = control(event.target)
    wake(pressed)
  }, options)
  window.addEventListener('pointerup', release, options)
  window.addEventListener('pointercancel', release, options)
  function reset() {
    hovered = null
    release()
  }
  window.addEventListener('blur', reset, options)
  document.documentElement.addEventListener('pointerleave', reset, options)
  reduced.addEventListener('change', reset, options)
  return () => {
    controller.abort()
    cancelAnimationFrame(frame)
    for (const element of active.keys()) element.style.removeProperty('scale')
    active.clear()
  }
}
