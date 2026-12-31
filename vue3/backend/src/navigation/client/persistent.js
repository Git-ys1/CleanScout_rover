// Layout adapter only; the widgets and their rendering remain upstream Vizanti.
const { profile } = await import(`${base_url}/profile.js`)
const { default: json } = await import(`${base_url}/default_widget_config`)
const defaults = JSON.parse(json)
const key = profile.storageKey
export function saveJsonToFile(data, filename) {
  const url = URL.createObjectURL(new Blob([JSON.stringify(data)], { type: 'application/json' }))
  const a = document.createElement('a'); a.href = url; a.download = filename; a.click(); URL.revokeObjectURL(url)
}
class Settings {
  constructor() { this.fromJSON(localStorage.getItem(key) || json) }
  fromJSON(value) {
    let saved
    try { saved = JSON.parse(value) } catch { saved = {} }
    Object.assign(this, structuredClone(defaults))
    // Never restore arbitrary widget IDs, topic names or executable configuration.
    if (saved && typeof saved === 'object') {
      for (const item of defaults.navbar) {
        const original = defaults[item.id], candidate = saved[item.id]
        if (!candidate || typeof candidate !== 'object') continue
        for (const [name, fallback] of Object.entries(original)) {
          if (['topic', 'fixed_frame', 'frame_visibility'].includes(name)) continue
          if (typeof candidate[name] === typeof fallback && ['number', 'boolean', 'string'].includes(typeof fallback)) this[item.id][name] = candidate[name]
        }
      }
      const v = saved.view
      if (v && Number.isFinite(v.scale) && v.scale > 0.01 && v.scale < 5000 && Number.isFinite(v.center?.x) && Number.isFinite(v.center?.y)) this.view = v
    }
  }
  save() {
    const copy = Object.fromEntries(Object.entries(this).filter(([key]) => !key.startsWith('_')))
    try { localStorage.setItem(key, JSON.stringify(copy)) } catch { /* private/full storage still supports the view */ }
  }
}
export const settings = new Settings()
