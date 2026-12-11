import type { ObjectDirective } from 'vue'

const cleanups = new WeakMap<HTMLElement, () => void>()

/** The lens follows the actual link bounds, including wrapped and scrollable rows. */
export const vGlassTrack: ObjectDirective<HTMLElement> = {
  mounted(track) {
    function place() {
      const selected = track.querySelector<HTMLElement>(':scope > .current, :scope > .selected')
      if (!selected) {
        track.removeAttribute('data-lens')
        return
      }
      track.style.setProperty('--lens-x', `${selected.offsetLeft}px`)
      track.style.setProperty('--lens-y', `${selected.offsetTop}px`)
      track.style.setProperty('--lens-w', `${selected.offsetWidth}px`)
      track.style.setProperty('--lens-h', `${selected.offsetHeight}px`)
      track.setAttribute('data-lens', '')
    }

    const resize = new ResizeObserver(place)
    function observeItems() {
      resize.disconnect()
      resize.observe(track)
      for (const item of track.children) resize.observe(item)
      place()
    }
    const changes = new MutationObserver(records => {
      if (records.some(record => record.type === 'childList')) observeItems()
      else place()
    })
    changes.observe(track, { childList: true, subtree: true, attributes: true, attributeFilter: ['class'] })
    observeItems()
    cleanups.set(track, () => {
      changes.disconnect()
      resize.disconnect()
    })
  },
  unmounted(track) {
    cleanups.get(track)?.()
    cleanups.delete(track)
  },
}
