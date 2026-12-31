import { readFileSync, readdirSync, realpathSync } from 'node:fs'
import path from 'node:path'
import { fileURLToPath } from 'node:url'
import { layout } from './layout.js'
import { profile } from '../../../shared/navigation-profile.mjs'

const root = fileURLToPath(new URL('../../../.vendor/vizanti/', import.meta.url))
const publicRoot = path.join(root, 'public')
const clientRoot = fileURLToPath(new URL('./client/', import.meta.url))
const modules = new Set(['elements', 'view', 'tf', 'util', 'status'])
const types = new Set(layout.navbar.map(item => item.type))
function read(relative) {
  let target
  try { target = realpathSync(path.join(publicRoot, relative)) }
  catch { throw Object.assign(new Error('NAV_DEPENDENCY_UNAVAILABLE: run the pinned source fetch script'), { status: 503 }) }
  if (!target.startsWith(realpathSync(publicRoot) + path.sep)) throw new Error('Vizanti path rejected')
  return readFileSync(target, 'utf8')
}
function replaceRequired(source, pattern, replacement) {
  if (!pattern.test(source)) throw new Error(`Pinned Vizanti adapter anchor missing: ${pattern}`)
  return source.replace(pattern, replacement)
}
function adapt(source, filename) {
  source = source.replaceAll('compression: "cbor"', 'compression: "none"').replaceAll("'tf/tfMessage'", "'tf2_msgs/TFMessage'")
  if (filename === 'tf.js') source = replaceRequired(source, /compression: "none"\s*\n\s*\}\);/, 'compression: "none", queue_length: 1\n\t\t});')
  if (filename === 'settings_script.js') source = source.replaceAll('localStorage.removeItem("settings")', `localStorage.removeItem(${JSON.stringify(profile.storageKey)})`)
  if (filename === 'map_script.js') {
    source = replaceRequired(source, /async function saveMap[\s\S]*?(?=let topic =)/, '')
    source = replaceRequired(source, /loadButton.addEventListener[\s\S]*?(?=const canvas =)/, '')
  }
  if (filename === 'map_modal.html') {
    source = replaceRequired(source, /<h4>Management<\/h4>[\s\S]*?(?=<hr class="dark_hr"\/?>)/, match => `<fieldset hidden disabled>${match}</fieldset>`)
  }
  // Fixed read-only set of widgets. Layer visibility and style remain editable.
  if (filename.endsWith('_modal.html')) source = source.replace(/<button[^>]*onclick="removeWidget[^>]*>[\s\S]*?<\/button>/g, '')
  return source
}
function templates() {
  return [...types].flatMap(type => readdirSync(path.join(publicRoot, 'templates', type))
    .filter(name => new RegExp(`^${type}_(icon|modal|view|script)\\.(html|js)$`).test(name))
    .map(name => ({ path: `${type}/${name}`, content: adapt(read(`templates/${type}/${name}`), name) })))
}
export function serveVizanti(res, id, asset,mode='simulation') {
  res.set({ 'Cache-Control': 'private, no-store', 'X-Content-Type-Options': 'nosniff',
    'Referrer-Policy': 'no-referrer', 'X-Frame-Options': 'SAMEORIGIN',
    'Content-Security-Policy': "default-src 'self'; script-src 'self' 'unsafe-inline'; style-src 'self' 'unsafe-inline'; img-src 'self' data: blob:; connect-src 'self'; worker-src 'self'; object-src 'self'; frame-ancestors 'self'; base-uri 'none'; form-action 'none'" })
  const base = `/navigation/${id}`
  if (!asset) {
    let html = read('index.html').replace('{% include "head.html" %}', read('head.html')).replace('{% include "iconbar.html" %}', read('iconbar.html'))
    html = html.replaceAll('{{ base_url }}', base).replace(/\{\{ url_for\('serve_static', path='([^']+)'\) \}\}/g, (_, file) => `${base}/${file}`)
    html = html.replace('</head>', `<link rel="stylesheet" href="${base}/cleanscout.css"></head>`)
    html = html.replace('</body>', `<script type="module" src="${base}/cleanscout.js"></script><style>.delete_button{display:none}</style></body>`)
    return res.type('html').send(html)
  }
  if (asset === 'templates/files') return res.type('js').send(`export default ${JSON.stringify(templates())};`)
  if (asset === 'default_widget_config') return res.type('js').send(`export default ${JSON.stringify(JSON.stringify(layout))};`)
  if (asset === 'ros_launch_params') return res.type('js').send(`export default ${JSON.stringify({mode,readonly:true})};`)
  if (asset === 'profile.js') return res.type('js').send(`export const profile = ${JSON.stringify(profile)};`)
  if (asset === 'cleanscout.css') return res.type('css').send(readFileSync(path.join(clientRoot, asset), 'utf8'))
  if (['cleanscout.js', 'zh-cn.js', 'js/modules/rosbridge.js', 'js/modules/persistent.js'].includes(asset)) {
    return res.type('js').send(readFileSync(path.join(clientRoot, path.basename(asset)), 'utf8'))
  }
  if (asset === 'js/main.js') {
    let source = read(asset)
    source = replaceRequired(source, /\tconst add = element_templates\["add"\];[\s\S]*?scripts.push\(createScript\(add.script, "addbutton"\)\);/, '')
    return res.type('js').send(source)
  }
  const allowed = asset === 'js/setup.js' || asset === 'css/style.css' || asset === 'templates/map/map_worker.js' ||
    /^assets\/(?:[\w-]+\/)*[\w.-]+\.(svg|png|json)$/.test(asset) ||
    ['js/lib/quaternion.min.js', 'js/lib/roslib.min.js'].includes(asset) ||
    (asset.startsWith('js/modules/') && modules.has(asset.slice(11, -3)) && asset.endsWith('.js'))
  if (!allowed || asset.includes('..')) return res.status(404).json({ error: 'NAV_ASSET_NOT_ALLOWED' })
  let target
  try { target = realpathSync(path.join(publicRoot, asset)) }
  catch { return res.status(404).json({ error: 'NAV_ASSET_NOT_FOUND' }) }
  if (!target.startsWith(realpathSync(publicRoot) + path.sep)) throw new Error('Vizanti path rejected')
  if (asset.endsWith('.js')) return res.type('js').send(adapt(read(asset), path.basename(asset)))
  // The deliberately ignored .vendor directory is a dot-directory; the whitelist above owns access.
  res.sendFile(target, { dotfiles: 'allow' })
}
