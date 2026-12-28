# 雷达视野与 Vue3 导航界面选型

2026-12-28 · C-6.0.3 后续调研。未改 AMCL、底盘参数、硬件、网页或云端。

## 是否必须露出整个雷达？

**定位不强制 360°；要保留全向运动，优先补足侧后方感知。** 只看照片无法知道激光扫描平面的实际遮挡，更无法判断后方是否有其他测距传感器。PAL Robotics 的同系列移动机械臂提供了可核实的例子：

- [TIAGo 差速底盘](https://docs.pal-robotics.com/edge/hardware/tiago/mobile-base)：前置激光的配置为 180°，另有三枚后向超声波及 IMU。后方近距测障不等于后方激光参与定位。
- [TIAGo 全向底盘](https://docs.pal-robotics.com/edge/hardware/tiago/mobile-base-omni)：配有两台激光测距仪。不能凭前面一个窗口推断整车视野。

### 为什么前视也能跑，为什么本车可能吃亏？

前方若有墙角、柱子等不同方向的固定结构，位置和航向可以同时受到约束，里程计提供帧间预测。长直走廊中两边平行墙容易确定横向距离，却很难判断沿走廊前进了多少；后方若有门角等独特结构，保留它们会有帮助。若后方也完全重复，增加视场不保证解决。静态墙线匹配、动态避障、控制周期超时是三件不同的事。

本车的遮挡和原生 180° 雷达也有区别。[Noetic likelihood_field 实现](https://github.com/ros-planning/navigation/blob/noetic-devel/amcl/src/amcl/sensors/amcl_laser.cpp#L230-L246)先按整个 ranges 数组等间隔选束，再跳过最大量程与 NaN。[当前参数](../catkin_ws/src/clbrobot_project/clbrobot/launch/amcl.launch)约抽 60 束。假设 1440 束中正好半圈无效，步长 24，进入匹配的可能只剩约 30 束；原生 180° 的数组若全有效，则可利用约 60 束。这是算例，不是当前实测。另需排查支架是否产生稳定的假近点。

[本车历史采样](teb_rear_blind_sector_and_km_recalibration.md) 47 帧：最大连续盲区约 141°，+60° 到 +75° 扇区有效回波约 4.7%；旧配置后半区约 98.2% 栅格被视作自由。此为旧工况，不代表当下比例。现有驱动保护禁止负向前进速度，但横移、原地旋转仍会让车体侧后角扫过盲区，静态地图也不知道身后新出现的物体。

### 最省改动的对照

1. 可逆地清出扫描平面，尽量保持雷达位置不变。若移动支架，复测 base_link → laser 外参，检查水平、线束及机械臂全行程遮挡。不以抬高到看不见低矮障碍为代价。
2. 同一地图、同一路线、同一参数跑两圈。录原始扫描、里程计、静态 TF、初始位姿及时间戳，标记已知位置。参考[性能采样表](C-6.0.3_单机导航实测与自动纠偏调研.md)。
3. 离线将同一份数据分别用完整圆周、后半无效但保留数组长度、真正裁成前半圈三种输入重放；裁剪时更新角度、首束时间和数组长度。相同初始条件、隔离不同定位器，不能回放原来的 map → odom 给待测 AMCL，也不接执行端。
4. 比较有效抽样束数、稳定墙体残差、已知停靠点偏差、定位跳变与计算开销。若裁剪后接近全视野，保留轻巧结构也有依据；但离线测试不能证明避障安全。即使恢复 360°，先不解禁倒车。

## Vue3：复用 ROS 消息，替换显示端

**不搬整个桌面 RViz，也不重造 ROS。** 开发期原 RViz 留作对照。第一版以香橙派桌面 my.rviz 的二维导航功能为验收清单，不要求网页直接解析 .rviz 或运行桌面插件。

| 现成项目 | 用途与取舍 |
| --- | --- |
| [Vizanti / ros1](https://github.com/MoffKalast/vizanti/blob/ros1/ReadMe.md) | 首选试用。作者明确支持 Ubuntu 20.04 + Noetic，复现 RViz 二维正交视图，支持目标和航点。它是独立 Web 应用而非 Vue 组件。先在隔离回放中做局域网对照，H5 可通过同源代理嵌入试用；小程序、App 需分别验证。 |
| [OSRF RVizWeb](https://github.com/osrf/rvizweb) | 参考如何把 Web 组件、rosbridge 和 TF 服务组合起来。其说明仍采用 Bower、Polymer 等旧工具链，不选为新前端基础。 |
| [rosbridge_suite / ros1](https://github.com/RobotWebTools/rosbridge_suite/tree/ros1) + [roslibjs](https://github.com/RobotWebTools/roslibjs) | 将 ROS 话题、服务经 WebSocket 提供给 JS。局域网可快速验证；正式版保留 Express 权限和中继。已有后端客户端时不必让浏览器再直连一次。 |
| [tf2_web_republisher](https://github.com/RobotWebTools/tf2_web_republisher) + [ros3djs](https://github.com/RobotWebTools/ros3djs) | 按需转发少量坐标系、扩展三维模型。只做当前二维地图不必先上 3D。实时扫描仍需按扫描时刻查 TF，不能简单拿最新车位姿贴图。 |

### 仓库已有的部分、缺口及实现顺序

- [Express 直连客户端](../../vue3/backend/src/integrations/ros/rosbridgeClient.js)已订阅 /odom 和 /scan 等，但[状态缓存](../../vue3/backend/src/integrations/ros/stateCache.js)的 updateScan 只记可用性与时间；[车端中继](../catkin_ws/src/csrpi_edge_relay/scripts/edge_relay.py)只取方向最近距离和 12 桶摘要。摘要无法还原激光点。当前 rover 入口关闭 Edge，车端导航与网页未打通。
- **本地验证**：首先让 Vizanti 与桌面 RViz 看同一份隔离回放，比较地图位置、轨迹、墙线和操作手感。禁止连接真实执行链；核实每个工具实际发布的话题和类型。Vizanti 不等价于完整桌面 RViz。
- **正式路径**：车端 ROS 订阅 → 车端按时间戳查 TF、筛选与降采样 → 已有设备中继主动连接 Express → Vue3 的二维 Canvas 图层。局域网可用 rosbridge 替代中间传输。不要把任意 ROS 发布/服务代理直接暴露给公网；不把云端放进控制周期。

| my.rviz 功能 | 首版信号与验收 |
| --- | --- |
| 底图与车位 | /map 的宽高、分辨率、原点及朝向；map → odom → base_link → laser；检查栅格坐标转屏幕时的 Y 轴与拖动方向。静态图按版本缓存。 |
| 雷达与定位 | /scan 按扫描时间变换至 map；/particlecloud、/amcl_pose 和 TF 可开关。无匹配 TF 时标记过期，不能硬套最新姿态。 |
| 导航轨迹与障碍 | /move_base/TebLocalPlannerROS/global_plan、local_plan，以及全局、局部 costmap 和增量更新。按消息 frame_id 变换，断流后重新取完整地图。 |
| 交互与状态 | 先只读，再加定位箭头、目标箭头和停止。定位送 /initialpose；目标必须走 /drive/goal，由 drive_guard 检查后转发。显示 /move_base/status、实际车速、数据年龄。区分取消导航和 /drive/stop（当前会结束会话）。禁止断线重放旧命令。 |

实现时使用[订阅节流、有限队列](https://github.com/RobotWebTools/rosbridge_suite/blob/ros1/ROSBRIDGE_PROTOCOL.md#344-subscribe)等机制，比较关闭网页、开启网页、开启 NoMachine 三种条件下控制周期和网络带宽。页面是否流畅不能替代板端测量。
