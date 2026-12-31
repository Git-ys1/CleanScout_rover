// Synthetic metres, seconds and ROS1 messages only. No device/network dependencies.
export const DEVICE = 'sim-lab-001'
export const topics = Object.freeze({
  '/map': 'nav_msgs/OccupancyGrid',
  '/tf_static': 'tf2_msgs/TFMessage',
  '/vizanti/tf_consolidated': 'tf2_msgs/TFMessage',
  '/scan': 'sensor_msgs/LaserScan',
  '/move_base/TebLocalPlannerROS/global_plan': 'nav_msgs/Path',
  '/move_base/TebLocalPlannerROS/local_plan': 'nav_msgs/Path',
  '/particlecloud': 'geometry_msgs/PoseArray',
  '/move_base/local_costmap/costmap': 'nav_msgs/OccupancyGrid',
  '/move_base/global_costmap/costmap': 'nav_msgs/OccupancyGrid',
})
export const vertices = [[-2, -1], [7, -1], [7, 2], [5, 2], [5, 5], [-2, 5]]
export const walls = vertices.map((point, i) => [point, vertices[(i + 1) % vertices.length]])
export const quaternion = yaw => ({ x: 0, y: 0, z: Math.sin(yaw / 2), w: Math.cos(yaw / 2) })
const position = (x, y) => ({ x, y, z: 0 })
const pose = (x, y, yaw = 0) => ({ position: position(x, y), orientation: quaternion(yaw) })
export function header(frame_id, tick = 0, epoch = 1700000000000) {
  const ms = epoch + tick * 100
  return { seq: tick, stamp: { secs: Math.floor(ms / 1000), nsecs: (ms % 1000) * 1e6 }, frame_id }
}
export function robotPose(tick) {
  const phase = (tick % 160) / 40
  if (phase < 1) return { x: phase * 2, y: 0, yaw: 0 }
  if (phase < 2) return { x: 2, y: 0, yaw: (phase - 1) * Math.PI / 2 }
  if (phase < 3) return { x: 2, y: (phase - 2) * 2, yaw: Math.PI / 2 }
  return { x: 2 * (4 - phase), y: 2 * (4 - phase), yaw: Math.PI / 2 * (4 - phase) }
}
function rayRange(x, y, angle) {
  const dx = Math.cos(angle), dy = Math.sin(angle)
  let best = 12
  for (const [[ax, ay], [bx, by]] of walls) {
    const sx = bx - ax, sy = by - ay, determinant = dx * sy - dy * sx
    if (Math.abs(determinant) < 1e-9) continue
    const t = ((ax - x) * sy - (ay - y) * sx) / determinant
    const u = ((ax - x) * dy - (ay - y) * dx) / determinant
    if (t >= 0.1 && u >= 0 && u <= 1) best = Math.min(best, t)
  }
  return best === 12 ? null : best
}
export function mapMessage(epoch) {
  const width = 120, height = 80, resolution = 0.1
  const data = Array.from({ length: width * height }, (_, i) => {
    const x = -3 + (i % width + 0.5) * resolution, y = -2 + (Math.floor(i / width) + 0.5) * resolution
    if (walls.some(([[ax, ay], [bx, by]]) => {
      const length = (bx - ax) ** 2 + (by - ay) ** 2
      const t = Math.max(0, Math.min(1, ((x - ax) * (bx - ax) + (y - ay) * (by - ay)) / length))
      return Math.hypot(x - ax - t * (bx - ax), y - ay - t * (by - ay)) < 0.071
    })) return 100
    return x > -2 && x < 7 && y > -1 && y < 5 && (x < 5 || y < 2) ? 0 : -1
  })
  return { header: header('map', 0, epoch), info: { map_load_time: header('map', 0, epoch).stamp,
    resolution, width, height, origin: pose(-3, -2) }, data }
}
export function snapshot(tick, epoch) {
  const p = robotPose(tick), h = frame => header(frame, tick, epoch)
  const transform = (parent, child, x, y, yaw = 0) => ({ header: h(parent), child_frame_id: child,
    transform: { translation: position(x, y), rotation: quaternion(yaw) } })
  const laserX = p.x + 0.25 * Math.cos(p.yaw), laserY = p.y + 0.25 * Math.sin(p.yaw)
  const count = 360, increment = Math.PI * 2 / count
  return {
    '/tf_static': { transforms: [transform('base_link', 'laser', 0.25, 0), transform('base_link', 'imu_link', 0, 0),
      transform('base_link', 'wheel_lf', 0.2, 0.18), transform('base_link', 'wheel_lr', -0.2, 0.18),
      transform('base_link', 'wheel_rf', 0.2, -0.18), transform('base_link', 'wheel_rr', -0.2, -0.18)] },
    '/vizanti/tf_consolidated': { transforms: [transform('map', 'odom', 0.4, 0.3),
      transform('odom', 'base_link', p.x - 0.4, p.y - 0.3, p.yaw)] },
    '/scan': { header: h('laser'), angle_min: -Math.PI, angle_max: Math.PI - increment,
      angle_increment: increment, time_increment: 0, scan_time: 0.1, range_min: 0.1, range_max: 12,
      ranges: Array.from({ length: count }, (_, i) => i % 53 === 0 ? null : rayRange(laserX, laserY, p.yaw - Math.PI + i * increment)), intensities: [] },
    '/move_base/TebLocalPlannerROS/global_plan': { header: h('map'),
      poses: [[0, 0], [2, 0], [2, 2], [3.5, 3.5]].map(([x, y]) => ({ header: h('map'), pose: pose(x, y) })) },
    '/move_base/TebLocalPlannerROS/local_plan': { header: h('base_link'),
      poses: Array.from({ length: 15 }, (_, i) => ({ header: h('base_link'), pose: pose(i * 0.09, Math.sin(i / 10) * 0.15) })) },
    '/particlecloud': { header: h('map'), poses: Array.from({ length: 24 }, (_, i) => {
      const a = i * Math.PI / 12, r = 0.08 + (i % 3) * 0.045
      return pose(p.x + r * Math.cos(a), p.y + r * Math.sin(a), p.yaw + Math.sin(a) * 0.12)
    }) },
    '/move_base/local_costmap/costmap': costmapMessage(tick, epoch, true),
  }
}

// Synthetic inflation around the same fixed walls. Local window moves in odom, not base_link.
export function costmapMessage(tick, epoch, local = false) {
  const p = robotPose(tick), resolution = 0.1, width = local ? 40 : 120, height = local ? 40 : 80
  const originX = local ? p.x - 2 - 0.4 : -3, originY = local ? p.y - 2 - 0.3 : -2
  const data = Array.from({ length: width * height }, (_, i) => {
    const x = originX + (i % width + 0.5) * resolution + (local ? 0.4 : 0)
    const y = originY + (Math.floor(i / width) + 0.5) * resolution + (local ? 0.3 : 0)
    const distance = Math.min(...walls.map(([[ax, ay], [bx, by]]) => {
      const dx = bx - ax, dy = by - ay
      const t = Math.max(0, Math.min(1, ((x - ax) * dx + (y - ay) * dy) / (dx * dx + dy * dy)))
      return Math.hypot(x - ax - t * dx, y - ay - t * dy)
    }))
    // Equivalent odom/map coordinates can differ at machine precision; quantize once to integer cost.
    return distance < 0.071 ? 100 : distance < 0.2 ? 99 : distance < 0.5 ? Math.ceil((0.5 - distance) * 180 - 1e-8) : 0
  })
  const stamp = header(local ? 'odom' : 'map', local ? tick : 0, epoch)
  return { header: stamp, info: { map_load_time: header('map', 0, epoch).stamp, resolution, width, height, origin: pose(originX, originY) }, data }
}
