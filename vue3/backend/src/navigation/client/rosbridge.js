import '../lib/roslib.min.js'
const {default:launch}=await import(`${base_url}/ros_launch_params`)

// ROSLIB remains the protocol client. Only this same-origin simulation URL exists.
const url = new URL(`${base_url}/ws`, location.href)
url.protocol = location.protocol === 'https:' ? 'wss:' : 'ws:'
class ReadOnlyConnection {
  constructor() {
    this.ros = new ROSLIB.Ros()
    this.connected = false
    this.status = 'Connecting'
    this.lastScanAt = 0
    this.lastSequence = null
    this.closed = false
    this.mode=launch.mode
    this.navigationState=null
    this.timer = null
    this.ros.on('connection', () => { this.connected = true; this.status = 'Connected'; this.changed() })
    this.ros.on('error', () => { this.status = 'Network unavailable'; this.changed() })
    this.ros.on('close', event => {
      this.connected = false
      this.status = event?.code === 1008 && event.reason === 'Access ended' ? 'Permission ended' : 'Disconnected'
      this.changed()
      // Recovery is explicit, never a background retry loop or a switch to another source.
    })
    this.ros.on('/scan', msg => { this.lastScanAt = Date.now(); this.lastSequence = msg.header.seq })
    this.ros.connect(url.href)
    if(this.mode==='live'){
      this.stateTopic=new ROSLIB.Topic({ros:this.ros,name:'/cleanscout/navigation_state',messageType:'cleanscout/NavigationState',compression:'none',queue_length:1})
      this.stateTopic.subscribe(msg=>{this.navigationState=msg;this.changed()})
    }
    this.topics = new ROSLIB.Service({ ros: this.ros, name: '/rosapi/topics', serviceType: 'rosapi/Topics' })
  }
  changed() { window.dispatchEvent(new Event('rosbridge_change')) }
  get_all_topics() {
    return new Promise((resolve, reject) => this.topics.callService(new ROSLIB.ServiceRequest({}), resolve, reject))
  }
  async get_topics(type) {
    const result = await this.get_all_topics()
    return result.topics.filter((_, index) => result.types[index] === type).sort()
  }
  close() {
    if (this.closed) return
    this.closed = true
    this.ros.close()
    this.ros.removeAllListeners()
  }
}
export const rosbridge = new ReadOnlyConnection()
