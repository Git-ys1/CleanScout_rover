// Process-local, per-device navigation cache. Never persists maps or scans to SQLite.
import { randomUUID } from 'node:crypto'
export const MAX_NAV_BYTES=8*1024*1024
export const NAV_TOPICS={
  '/map':'nav_msgs/OccupancyGrid','/tf':'tf2_msgs/TFMessage','/tf_static':'tf2_msgs/TFMessage',
  '/scan':'sensor_msgs/LaserScan','/odom':'nav_msgs/Odometry','/amcl_pose':'geometry_msgs/PoseWithCovarianceStamped',
  '/move_base/TebLocalPlannerROS/global_plan':'nav_msgs/Path','/move_base/TebLocalPlannerROS/local_plan':'nav_msgs/Path',
  '/move_base/status':'actionlib_msgs/GoalStatusArray','/move_base/result':'move_base_msgs/MoveBaseActionResult',
  '/move_base/feedback':'move_base_msgs/MoveBaseActionFeedback','/particlecloud':'geometry_msgs/PoseArray',
  '/move_base/global_costmap/costmap':'nav_msgs/OccupancyGrid','/move_base/local_costmap/costmap':'nav_msgs/OccupancyGrid',
}
export const LIVE_TOPICS={...NAV_TOPICS,'/vizanti/tf_consolidated':'tf2_msgs/TFMessage','/cleanscout/navigation_state':'cleanscout/NavigationState'}
delete LIVE_TOPICS['/tf']
const finite=Number.isFinite
const frameId=v=>typeof v==='string'&&v.length>0&&v.length<=160
const stamp=s=>s&&Number.isSafeInteger(s.secs)&&s.secs>=0&&Number.isInteger(s.nsecs)&&s.nsecs>=0&&s.nsecs<1e9
const time=s=>s.secs*1000+s.nsecs/1e6
const xyz=p=>p&&['x','y','z'].every(k=>finite(p[k]))
const quat=q=>q&&['x','y','z','w'].every(k=>finite(q[k]))&&Math.abs(q.x*q.x+q.y*q.y+q.z*q.z+q.w*q.w-1)<0.02
const pose=p=>p&&xyz(p.position)&&quat(p.orientation)
const header=h=>h&&frameId(h.frame_id)&&stamp(h.stamp)
const fail=()=>{throw new Error('NAV_INVALID_FRAME')}
function validate(topic,m){
  if(!m||typeof m!=='object')fail()
  if(topic==='/tf'||topic==='/tf_static'){
    if(!Array.isArray(m.transforms)||m.transforms.length>256)fail()
    for(const t of m.transforms)if(!header(t.header)||!frameId(t.child_frame_id)||t.header.frame_id===t.child_frame_id||!xyz(t.transform?.translation)||!quat(t.transform?.rotation))fail()
    return
  }
  // Action envelopes legitimately have an empty header.frame_id (not spatial data).
  if(topic.startsWith('/move_base/')&&['/move_base/status','/move_base/result','/move_base/feedback'].includes(topic)){
    if(!stamp(m.header?.stamp))fail()
  }else if(!header(m.header))fail()
  if(NAV_TOPICS[topic]==='nav_msgs/OccupancyGrid'){
    const i=m.info,n=i?.width*i?.height
    if(!Number.isInteger(i?.width)||!Number.isInteger(i?.height)||i.width<1||i.height<1||n>1048576||!finite(i.resolution)||i.resolution<=0||!pose(i.origin)||!Array.isArray(m.data)||m.data.length!==n||m.data.some(v=>!Number.isInteger(v)||v< -1||v>100))fail()
  }else if(topic==='/scan'){
    if(!['angle_min','angle_max','angle_increment','range_min','range_max','time_increment','scan_time'].every(k=>finite(m[k]))||m.range_max<=m.range_min||!m.angle_increment||!Array.isArray(m.ranges)||m.ranges.length>32768||m.ranges.some(v=>v!==null&&!finite(v))||!Array.isArray(m.intensities)||![0,m.ranges.length].includes(m.intensities.length)||m.intensities.some(v=>v!==null&&!finite(v)))fail()
  }else if(NAV_TOPICS[topic]==='nav_msgs/Path'||topic==='/particlecloud'){
    if(!Array.isArray(m.poses)||m.poses.length>20000||m.poses.some(p=>topic==='/particlecloud'?!pose(p):!header(p.header)||!pose(p.pose)))fail()
  }else if(topic==='/odom'||topic==='/amcl_pose'){
    if(!pose(m.pose?.pose)||!Array.isArray(m.pose.covariance)||m.pose.covariance.length!==36||m.pose.covariance.some(v=>!finite(v)))fail()
  }else if(topic==='/move_base/status'){
    if(!Array.isArray(m.status_list)||m.status_list.length>256)fail()
  }
}
export class LiveNavigation {
  constructor(){this.devices=new Map()}
  begin(id,streamId,send){
    if(!/^[\w.-]{1,80}$/.test(id)||typeof streamId!=='string'||!/^[a-f\d-]{36}$/i.test(streamId))fail()
    if(!this.devices.has(id)&&this.devices.size>=32)throw new Error('NAV_DEVICE_LIMIT')
    const d={id,streamId,send,connected:true,mapId:null,revision:randomUUID(),seq:new Map(),messages:new Map(),statics:new Map(),dynamic:new Map(),catalog:null,lastError:null,snapshot:null,pending:new Set()}
    this.devices.set(id,d)
    return d
  }
  end(id,streamId){const d=this.devices.get(id);if(d?.streamId===streamId){d.connected=false;d.send=null}}
  request(id){
    const d=this.devices.get(id)
    if(!d?.connected)throw new Error('NAV_DEVICE_DISCONNECTED')
    if(d.pending.size>=4)throw new Error('NAV_SNAPSHOT_PENDING')
    const requestId=randomUUID();d.pending.add(requestId)
    if(!d.send({op:'nav_snapshot_request',navVersion:1,deviceId:id,streamId:d.streamId,requestId,resources:['catalog','map','tf_static']})){d.pending.delete(requestId);throw new Error('NAV_SNAPSHOT_SEND_FAILED')}
    return requestId
  }
  accept(id,streamId,f){
    const d=this.devices.get(id)
    if(!d||!d.connected||d.streamId!==streamId||f.deviceId!==id||f.streamId!==streamId||f.navVersion!==1||!Number.isSafeInteger(f.seq)||f.seq<1||!finite(f.sentAtMs)||!(f.mapId===null||typeof f.mapId==='string'&&f.mapId.length<=256))fail()
    const key=f.op==='nav_message'?f.topic:f.op
    if(!['nav_message','nav_catalog','nav_snapshot_done','nav_error'].includes(f.op))fail()
    if(f.seq<=(d.seq.get(key)||0))return false
    if(f.op==='nav_message'){
      if(!Object.hasOwn(NAV_TOPICS,f.topic)||f.type!==NAV_TOPICS[f.topic])fail()
      try{validate(f.topic,f.msg)}catch{throw new Error('NAV_INVALID_MESSAGE:'+f.topic)}
      if(f.topic==='/map'&&(!f.mapId||f.msg.header.frame_id.replace(/^\//,'')!=='map'))fail()
    }else if(f.op==='nav_catalog'){
      if(f.fixedFrame!=='map'||!Array.isArray(f.points)||f.points.length>128||!Array.isArray(f.topics)||f.topics.length>64||f.control?.enabled!==false)fail()
      for(const p of f.points)if(typeof p.name!=='string'||p.name.length>80||typeof p.valid!=='boolean'||p.valid&&(p.mapId!==f.mapId||p.frame!=='map'||![p.x,p.y,p.yawRad].every(finite)))fail()
    }else if(f.op==='nav_snapshot_done'){
      if(!d.pending.has(f.requestId)||typeof f.ok!=='boolean'||!Array.isArray(f.missing)||f.missing.length>3)fail()
    }else if(typeof f.code!=='string'||f.code.length>120)fail()
    d.seq.set(key,f.seq)
    if(f.op==='nav_catalog'||f.op==='nav_message'&&f.topic==='/map'){
      if(f.mapId&&d.mapId!==f.mapId){
        // A map first appearing must not discard earlier static TF or same-map packets.
        if(d.mapId){d.dynamic.clear();d.catalog=null;d.snapshot=null;d.revision=randomUUID()}
        for(const [topic,entry] of d.messages)if(topic!=='/tf_static'&&entry.mapId!==f.mapId)d.messages.delete(topic)
        d.mapId=f.mapId
      }
    }
    if(f.op==='nav_message'){
      if(f.topic==='/tf'||f.topic==='/tf_static'){
        if(f.topic==='/tf'&&d.mapId&&f.mapId!==d.mapId)return false
        const target=f.topic==='/tf_static'?d.statics:d.dynamic
        for(const original of f.msg.transforms){
          const t=structuredClone(original);t.header.frame_id=t.header.frame_id.replace(/^\//,'');t.child_frame_id=t.child_frame_id.replace(/^\//,'')
          if(!target.has(t.child_frame_id)&&target.size>=256)throw new Error('NAV_TF_LIMIT')
          if(f.topic==='/tf_static')target.set(t.child_frame_id,t)
          else{const history=target.get(t.child_frame_id)||[];history.push(t);if(history.length>120)history.shift();target.set(t.child_frame_id,history)}
        }
      }else if(!d.mapId||f.mapId===d.mapId)d.messages.set(f.topic,{msg:f.msg,seq:f.seq,received:Date.now(),mapId:f.mapId})
    }else if(f.op==='nav_catalog'){d.catalog=f;d.lastError=null}
    else if(f.op==='nav_error')d.lastError=f.code
    else{d.pending.delete(f.requestId);d.snapshot={ok:f.ok,missing:f.missing}}
    return true
  }
  transforms(d,scan){
    const all=new Map(d.statics),at=scan?time(scan.header.stamp):null
    for(const [child,history] of d.dynamic){
      const best=at===null?history.at(-1):history.reduce((a,b)=>Math.abs(time(a.header.stamp)-at)<=Math.abs(time(b.header.stamp)-at)?a:b)
      if(at===null||Math.abs(time(best.header.stamp)-at)<=100)all.set(child,best)
    }
    const linked=start=>{let p=start.replace(/^\//,''),seen=new Set();while(p!=='map'){if(seen.has(p)||!all.has(p))return false;seen.add(p);p=all.get(p).header.frame_id}return true}
    return {transforms:[...all.values()],ready:!!scan&&linked(scan.header.frame_id)&&linked('base_link')}
  }
  state(id){
    const d=this.devices.get(id)
    if(!d)return {mode:'live',connected:false,deviceId:id,points:[],missing:['map','scan','tf']}
    const scan=d.messages.get('/scan'),map=d.messages.get('/map'),tf=this.transforms(d,scan?.msg)
    return {mode:'live',deviceId:id,connected:d.connected,streamId:d.streamId,revision:d.revision,mapId:d.mapId,
      scanAgeMs:scan?Date.now()-scan.received:null,tfReady:tf.ready,
      map:map?{info:map.msg.info,frame:map.msg.header.frame_id}:null,
      points:d.catalog?.points||[],lastError:d.lastError,snapshot:d.snapshot,control:{enabled:false},
      available:[...d.messages.keys(),...(d.statics.size?['/tf_static']:[])],
      navigation:d.messages.get('/move_base/status')?.msg?.status_list||[],
      result:d.messages.get('/move_base/result')?.msg||null,
      missing:[...(!map?['map']:[]),...(!scan?['scan']:[]),...(!tf.ready?['tf']:[])]}
  }
  frames(id){
    const d=this.devices.get(id),state=this.state(id),out=[['/cleanscout/navigation_state',state,'state']]
    if(!d?.connected)return out
    const scan=d.messages.get('/scan'),tf=this.transforms(d,scan?.msg)
    out.push(['/tf_static',{transforms:[...d.statics.values()]},JSON.stringify([...d.statics.values()])])
    out.push(['/vizanti/tf_consolidated',{transforms:tf.transforms},JSON.stringify(tf.transforms)])
    for(const [topic,entry] of d.messages){
      if(topic==='/scan'&&(!tf.ready||!state.map||Date.now()-entry.received>1000))continue
      out.push([topic,entry.msg,`${d.revision}:${entry.seq}`])
    }
    return out
  }
}
export const liveNavigation=new LiveNavigation()
