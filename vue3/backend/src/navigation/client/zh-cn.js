// Presentation-only adapter for the pinned upstream widgets. ROS identifiers stay intact.
import { profile } from './profile.js'
const words = new Map(Object.entries({
  'Global Settings': '全局设置', 'Settings': '全局设置', 'Ok': '正常', 'Ok.': '正常',
  'Fixed Frame:': '固定坐标系：', 'Background Color:': '背景颜色：',
  'Auto fullscreen on mobile touchscreens:': '触屏设备自动全屏：',
  "Maximizes page on the next touch whenever the page isn't fullscreen. Still a bit experimental.": '非全屏时，下一次触摸将进入全屏（实验功能）。',
  'Manage settings': '配置管理', '⇑ Export': '⇑ 导出', '⇓ Import': '⇓ 导入',
  'Exporting the current configuration will save the widget layout, settings, camera pose, and other info, so it can be imported later, or so it can be': '导出图层布局、参数与视图位置，便于再次导入，或',
  'set as a default config': '设为默认配置',
  'Reset Camera View': '重置视图', 'Reset Layout to default': '恢复默认布局',
  'Reset only the camera to its default pose (zero relative to the fixed frame link).': '仅重置视图，中心回到固定坐标系原点。',
  'Clear layout and import server defaults.': '清除本地布局，恢复服务端默认设置。',
  'Are you sure you want to delete your saved widget setup? This will refresh the page.': '确认清除保存的图层配置并恢复默认布局？页面将刷新。',
  'Save as file (.json will be appended automatically):': '保存文件名（自动添加 .json）：',
  'Are you sure about that?': '请确认是否重置配置。',
  'Grid Renderer': '米制网格', 'Frame:': '坐标系：', '<fixed_frame>': '<固定坐标系>',
  'The grid is rendered in the XY plane of the selected frame. Tilted frames render as a sheared grid, and are hidden entirely when viewed edge-on.': '网格位于所选坐标系的 XY 平面；倾斜时随坐标变换，侧视时隐藏。',
  'Autoscale': '自动调整间距', 'Off': '关闭', 'Rough': '很粗', 'Coarse': '粗', 'Fine': '细', 'Very Fine': '很细',
  'If autoscale is off, the fixed size grid will stop rendering when the line density gets too high (to prevent lag).': '关闭自动调整后，网格过密时暂停绘制，避免卡顿。',
  'Style and Size': '样式与尺寸', 'Renders a grid relative to the fixed frame.': '按固定坐标系显示网格。',
  'Step (meter):': '网格间距（米）：', 'Line thickness (px):': '线宽（像素）：', 'Color:': '颜色：',
  'Subdivision Style': '子网格样式', 'Each step can be divided further.': '每个主网格可以继续细分。',
  'Number of subcells per cell:': '每格细分数：',
  'Map': '地图', 'Topic:': '话题：',
  'Display a nav_msgs/OccupancyGrid message that typically represents a 2D map or navigational costmap.': '显示二维占据栅格地图或导航代价地图（nav_msgs/OccupancyGrid）。',
  'Colour scheme:': '配色方案：', 'Costmap': '代价地图', 'Raw': '原始值',
  'Raw + White Transparency': '原始值（白色透明）', 'Raw + Black Transparency': '原始值（黑色透明）',
  'Sonar (Raw as False-colour HDR)': '声呐伪彩色', 'Opacity:': '不透明度：',
  'Socket throttle (ms):': '订阅间隔（毫秒）：', 'Use Timestamp:': '按消息时间定位：',
  'Rendering maps at their published timestamp causes them to lag behind when focusing on frames other than the map frame. Rviz uses the latest timestamp instead, which this emulates. Enable for technically correct rendering.': '开启后按消息时间定位；关闭时使用最新坐标变换。切换到地图以外的固定坐标系时，两者可能显示不同。',
  'Laser Scan': '激光扫描', 'TF Frame:': '扫描坐标系：', 'TF frame:': '扫描坐标系：',
  'Angle:': '角度范围：', 'Angle increment:': '角度步长：', 'Points:': '点数：',
  'Scan time:': '扫描周期：', 'Min:': '最小量程：', 'Max:': '最大量程：',
  'Renders lidar scan points based on sensor_msgs/LaserScan data.': '根据 sensor_msgs/LaserScan 显示雷达扫描点。',
  'Thickness (m):': '点大小（米）：', 'Colour:': '颜色：',
  'Laser scans are typically high bandwidth topics, and as such can easily cause TCP congestion. Lower the socket throttle rate to get faster data updates, but note that other visualizers may stutter.': '激光数据占用较高带宽。减小订阅间隔可加快刷新，但也会增加传输和绘制负担。',
  'Path': '路径', 'Display a nav_msgs/Path.': '显示规划路径（nav_msgs/Path）。', 'Distance:': '长度：',
  'Pose Array': '位姿数组', 'Display an array of Poses as a cloud of arrows.': '用箭头显示位置与朝向。', 'Arrow scale:': '箭头大小：',
  'TF Frame Renderer': 'TF 坐标系', 'Names:': '名称：', 'Axes:': '坐标轴：', 'Lines:': '连线：',
  'Scale:': '大小：', 'Frames:': '坐标系列表：', 'Enable All': '全部显示', 'Standard Only': '仅常用坐标系', 'Disable All': '全部隐藏',
  'Empty topic.': '未选择话题。', 'No data received.': '尚未收到数据。', 'No TF data received yet.': '尚未收到坐标变换。',
  'Received empty map.': '收到空地图。', 'Received uninitialized list of poses. Wat.': '收到未初始化的位姿列表。',
  'Transform frame is an empty string, falling back to fixed frame. Fix your publisher ;)': '消息未指定坐标系，暂按固定坐标系显示。',
  'Map transform not available yet, using identity transform.': '地图变换尚未就绪，暂按单位变换显示。',
  'Grid plane is edge-on to the view, not rendering.': '网格平面正对侧面，已暂停绘制。',
  'Too many lines to render, increase step size': '网格过密，请增大间距。',
  'No frame selected, defaulting to odom': '未选择坐标系，使用默认坐标系。',
}))
const labels = { settings_default: '全局设置', ...Object.fromEntries(profile.layers.map(({ id, label }) => [id, label])) }
const mapSelects = new Set(profile.layers.filter(layer => layer.type === 'map').map(layer => `${layer.id}_colour_scheme`))
export function translate(text) {
  const value = text.replace(/\s+/g, ' ').trim()
  if (words.has(value)) return words.get(value)
  if (value.startsWith('Status: ')) return '状态：' + translate(value.slice(8))
  const missing = value.match(/^Required transform frame "(.*)" not found\.$/)
  if (missing) return `缺少坐标系“${missing[1]}”的变换。`
  const pending = value.match(/^Transform to frame '(.*)' not yet available\.$/)
  if (pending) return `尚未收到到坐标系“${pending[1]}”的变换。`
  const disabled = value.match(/^(.*) \((Map|Path|Scan) rendering disabled\)$/)
  if (disabled) return `${disabled[1]}（图层已隐藏）`
  for (const prefix of ['TF frame:', 'TF Frame:', 'Angle increment:', 'Scan time:', 'Points:', 'Distance:', 'Angle:', 'Frame:', 'Min:', 'Max:']) {
    if (value.startsWith(prefix + ' ')) return words.get(prefix) + value.slice(prefix.length).trim().replace(' to ', ' 至 ')
  }
  return text
}

export function installChineseUI() {
  document.documentElement.lang = 'zh-CN'
  document.title = 'Vizanti · 导航图层'
  const previousConfirm = window.confirm, previousPrompt = window.prompt
  window.confirm = message => previousConfirm.call(window, translate(String(message)))
  window.prompt = (message, initial) => previousPrompt.call(window, translate(String(message)), initial)
  function localize(node) {
    if (node.nodeType === Node.TEXT_NODE) {
      const element = node.parentElement
      if (!element || element.closest('script,style,textarea,[contenteditable]')) return
      // Topic/frame identifiers are data. Translate only explicit, enumerated option captions.
      const select = element.closest('select')
      if (select && !(mapSelects.has(select.id) || select.id === 'grid_default_autoscale' || (select.id === 'grid_default_frame' && element.getAttribute('value') === ''))) return
      if (element.closest('[id$="_frames"]')) return
      const translated = translate(node.data)
      if (translated !== node.data) node.data = translated
      return
    }
    if (node.nodeType !== Node.ELEMENT_NODE || node.matches('script,style,textarea,[contenteditable]')) return
    for (const child of node.childNodes) localize(child)
    if (node.matches('.icon[id]') && !node.dataset.label) {
      const id = node.id.replace(/_icon$/, ''), label = labels[id]
      const graphic = node.querySelector('img,object')
      if (label && graphic) {
        node.dataset.label = label
        node.title = `设置${label}`; node.tabIndex = 0
        node.setAttribute('role', 'button'); node.setAttribute('aria-label', `设置${label}`)
        graphic.removeAttribute('onclick'); graphic.setAttribute('aria-hidden', 'true')
        node.onclick = () => {
          // Settings/map/TF attach refresh handlers to the image, other widgets to the wrapper.
          if (graphic.tagName === 'IMG') graphic.dispatchEvent(new MouseEvent('click', { bubbles: false }))
          window.openModal(`${id}_modal`)
          document.querySelector(`#${id}_modal .nav-modal-close`)?.focus()
        }
      }
    }
    if (node.matches('.modal_inner') && !node.querySelector('.nav-modal-close')) {
      const modal = node.closest('.modal_outer'), id = modal.id.replace(/_modal$/, '')
      const heading = node.querySelector('h3')
      if (heading && labels[id]) heading.textContent = labels[id]
      modal.setAttribute('role', 'dialog'); modal.setAttribute('aria-label', labels[id] || '图层设置')
      const close = document.createElement('button')
      close.type = 'button'; close.className = 'nav-modal-close'; close.textContent = '关闭 ×'
      close.onclick = () => { modal.style.display = 'none'; document.getElementById(`${id}_icon`)?.focus() }
      node.prepend(close)
    }
  }
  localize(document.body)
  const observer = new MutationObserver(records => {
    for (const record of records) {
      if (record.type === 'characterData') localize(record.target)
      else for (const node of record.addedNodes) localize(node)
    }
  })
  observer.observe(document.body, { childList: true, subtree: true, characterData: true })
  function keydown(event) {
    if (event.key === 'Escape') {
      for (const modal of document.querySelectorAll('.modal_outer')) {
        if (modal.style.display === 'flex') modal.querySelector('.nav-modal-close')?.click()
      }
    } else if (['Enter', ' '].includes(event.key) && event.target.matches('.icon[role="button"]')) {
      event.preventDefault(); event.target.click()
    }
  }
  document.addEventListener('keydown', keydown)
  return () => { observer.disconnect(); document.removeEventListener('keydown', keydown); window.confirm = previousConfirm; window.prompt = previousPrompt }
}
