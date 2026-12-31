import { rosbridge } from './js/modules/rosbridge.js'
import { view } from './js/modules/view.js'
import { tf } from './js/modules/tf.js'
import { settings } from './js/modules/persistent.js'
import { installChineseUI } from './zh-cn.js'

const disposeChineseUI = installChineseUI()
let following = false, closed = false
let lastMap=null,autoFitted=false
const pointsCanvas=document.createElement('canvas');pointsCanvas.style.cssText='position:fixed;inset:0;pointer-events:none;z-index:8';document.body.appendChild(pointsCanvas)
function fitMap(){
  const i=rosbridge.navigationState?.map?.info
  if(!i){view.center={x:2.5,y:-2};view.scale=Math.min(innerWidth/13,innerHeight/9)}
  else{const q=i.origin.orientation,yaw=Math.atan2(2*(q.w*q.z+q.x*q.y),1-2*(q.y*q.y+q.z*q.z)),w=i.width*i.resolution,h=i.height*i.resolution;view.center={x:i.origin.position.x+Math.cos(yaw)*w/2-Math.sin(yaw)*h/2,y:-(i.origin.position.y+Math.sin(yaw)*w/2+Math.cos(yaw)*h/2)};view.scale=Math.min(innerWidth/(Math.abs(w*Math.cos(yaw))+Math.abs(h*Math.sin(yaw))+1),innerHeight/(Math.abs(w*Math.sin(yaw))+Math.abs(h*Math.cos(yaw))+1))}
  view.sendUpdateEvent()
}
function drawPoints(){
  pointsCanvas.width=innerWidth;pointsCanvas.height=innerHeight;const ctx=pointsCanvas.getContext('2d')
  for(const p of rosbridge.navigationState?.points||[]){
    if(!p.valid||p.mapId!==rosbridge.navigationState.mapId)continue
    const v=view.fixedToScreen(p),angle=-p.yawRad
    ctx.save();ctx.translate(v.x,v.y);ctx.rotate(angle);ctx.strokeStyle=p.name==='A'?'#4ce69a':'#ff7676';ctx.fillStyle=ctx.strokeStyle;ctx.lineWidth=3
    ctx.beginPath();ctx.moveTo(0,0);ctx.lineTo(28,0);ctx.lineTo(20,-6);ctx.moveTo(28,0);ctx.lineTo(20,6);ctx.stroke();ctx.restore()
    ctx.font='bold 16px sans-serif';ctx.fillStyle='#fff';ctx.fillText(p.name,v.x+7,v.y-12)
  }
}
const ids = new Set(settings.navbar.map(widget => widget.id))
function onTransform() {
  const pose = tf.absoluteTransforms.base_link
  if (following && pose) {
    view.center = { x: pose.translation.x, y: -pose.translation.y }
    view.sendUpdateEvent()
  }
}
function receive(event) {
  if (event.source !== parent || event.origin !== location.origin || event.data?.source !== 'cleanscout-shell') return
  const { action, value, id } = event.data
  if (action === 'follow') { following = value === true; onTransform() }
  if (action === 'fit') { following = false;fitMap() }
  if (action === 'layer' && ids.has(id)) {
    const canvas = document.getElementById(`${id}_canvas`)
    if (canvas) canvas.style.visibility = value === true ? 'visible' : 'hidden'
  }
  if (action === 'dispose') dispose()
}
function report() {
  const live=rosbridge.mode==='live',nav=rosbridge.navigationState
  const ageMs = live ? (nav?.scanAgeMs??null) : rosbridge.lastScanAt ? Date.now() - rosbridge.lastScanAt : null
  if(live&&nav?.map&&!autoFitted){autoFitted=true;lastMap=nav.mapId;fitMap()}
  drawPoints()
  parent.postMessage({ source: 'cleanscout-nav', connected: rosbridge.connected&&(!live||nav?.connected===true), ageMs,live:nav,
    sequence: rosbridge.lastSequence, forbidden: rosbridge.status === 'Permission ended',
    ready: !!document.getElementById('map_default_canvas'),
    pose: tf.absoluteTransforms.base_link?.translation || null }, location.origin)
}
function dispose() {
  if (closed) return
  closed = true
  disposeChineseUI()
  clearInterval(heartbeat)
  window.removeEventListener('message', receive)
  window.removeEventListener('tf_changed', onTransform)
  window.removeEventListener('rosbridge_change', report)
  for (const id of ids) window.dispatchEvent(new Event(`${id}_destroy`))
  rosbridge.close()
  pointsCanvas.remove()
}
window.addEventListener('message', receive)
window.addEventListener('tf_changed', onTransform)
window.addEventListener('rosbridge_change', report)
window.addEventListener('view_changed',drawPoints)
window.addEventListener('pagehide', dispose, { once: true })
const heartbeat = setInterval(report, 250)
report()
