# V3.0.2 实车只读导航网页接入

2026-12-31，codexB 实施，交主人验收。主人明确要求直接 SSH 完成接入，本轮已连接实车，并保留原普通 rover 导航进程。

## 当前实际效果

地址：`http://127.0.0.1:5178/#/pages/navigation/index`。刷新或点击“重新连接”后，优先选择在线真实设备，显示“香橙派实车数据 · 只读”。

- 实车地图为 384×608；通过真实浏览器验证地图画布和激光画布存在实际绘制像素，不是只有 WebSocket 连接成功。
- 接收完整扫描、TF、定位、粒子、导航状态和 A/B。浏览器检验 A/B 均有效，变换包含 map、odom、base_link、laser 与四轮。
- A/B 在图上按真实位置与朝向显示标签及箭头。网页保留 my.rviz 的二维图层和原版 Vizanti 绘图。
- 页面按真实地图尺寸与原点自动缩放，显示接收新鲜度、缺失项、状态码中文说明；地图/连接代次变化时要求显式重新连接，不复用旧画布冒充实时。
- 初始位姿和目标操作按钮明确禁用；当前的 A/B 朝向箭头不是可操作的 RViz 定位/导航工具。C 尚未交付受控控制契约，V 未绕过 guard 发布目标。
- 停车时尚未验证移动中的路径、贴图精度和端到端延迟；两张代价图目前未由 C 通道提供。缺失图层没有使用模拟数据补位。

当前实车证据保存在被忽略的 `vue3/.runtime.local/navigation-live/desktop.png`，不复制私人地图截图到可提交的发布目录。

## 运行位置与边界

| 组件 | 本轮运行位置 |
| --- | --- |
| 前端 | PC loopback 5178 |
| Express / Agent API | PC loopback 3013，保留原本机聊天 |
| 独立 Edge 入站 | PC WLAN 私网地址 3015，仅 `/edge/ros` WebSocket，普通 HTTP 返回 404 |
| 实车只读旁路 | 香橙派 `/edge_lan_readonly`，运行 C 原有 `lan_readonly.py` |
| V 的凭证输入包装器 | `/home/orangepi/cleanscout_vline/edge/edge-readonly-stdin.py` |
| V 的旁路运行文件 | 同目录 `readonly.pid`、`readonly.log` |

使用专用随机设备令牌，注册端只保存 bcrypt 哈希。令牌仅在本机进程、SSH 标准输入及板端子进程管道内传递，没有读取或替换 C 的凭证文件，没有把令牌放进 argv、ROS 参数或报告。局域网 WS 仍为明文，沿用已约定的可信私网联调条件。

V 包装器只替代 C 的凭证读取入口，仍调用 C 的 endpoint、依赖版本检查和 main；ROS 订阅、只读开关及断线退出逻辑由 C 原实现负责。没有修改 C 源文件或 ROS 启动文件，没有安装依赖，没有修改防火墙。

实测 `rosnode info /edge_lan_readonly`：12 个订阅，唯一发布为 `/rosout`；原 `/amcl`、`/move_base`、`/drive_guard`、雷达、RViz 等仍在。未发送目标、取消、速度或重定位。

## 下次启动

现在已经运行，无需重复启动。以后重启 PC 服务时，在 `vue3`：

```powershell
npm run dev:robot -- --lan-host <PC当前私网IPv4>
```

确认没有正在运行的只读旁路后，在另一个 `vue3` 终端：

```powershell
python -B scripts/connect-navigation-board.py --host <香橙派IPv4> --pc <PC当前私网IPv4> --port 3015
```

脚本隐藏询问 SSH 密码和本机工作台 admin 密码，也支持进程环境变量注入。不会读取其他实例账号、SSH 私钥或浏览器登录资料。每次显式启动注册一个新的临时设备身份；断开的旧身份可能保留在设备列表，优先选择“实车在线”。当前没有自动重连或令牌持久化，不需要修改 C 的现有令牌。

脚本要求目标主机名为 `orangepi5max`、普通 move_base 正在运行、只读节点未存在，且 PC 接收端可达；失败即停止，不抢占现有旁路。SSH 首次主机密钥仅本次进程接受，未持久保存已知主机；后续长期部署应由主人管理固定主机校验。

仅退出本轮旁路，可在已加载 ROS 环境的香橙派终端执行 `rosnode kill /edge_lan_readonly`。这不停止普通导航；本单未执行整车停止命令。

## 协议与缓存

- `hello_ack` 协商 navigation readonly v1，回显 streamId；设备认证仍强制开启。仅授权管理员默认可查看真实设备；普通用户需 `NAV_DEVICE_USERS` 按设备明确分配用户名。
- 接收 nav_catalog、nav_message、nav_error、nav_snapshot_done。首次连接请求 catalog/map/tf_static。旧摘要协议继续兼容；只读会话拒绝旧运动/风机发送接口。
- 地图、扫描、消息大小/类型、TF 与帧序号有边界校验；最大单帧 8 MiB、地图最多 1048576 格。序号按话题/op 去重，streamId 防止旧连接混入。
- 真实图像数据不逐帧写库。每设备每话题缓存最新值；静态 TF 按 child 合并；动态 TF 每 child 保留最多 120 个样本，最多 256 个 child。
- 扫描按原 ROS stamp 查找最近 TF，完整链缺失或时间差超过 100 ms 时不发送该扫描；没有插值、逐束运动补偿或跨机时钟延迟证明。
- 首次地图到来保留已收到的同图数据和静态 TF；后续 mapId 改变清理地图关联缓存。慢浏览器限制发送积压，地图保留缓存待能发送时再发；不会无限堆积动态帧。
- 目前显式重新连接网页使用当前车端缓存；服务重启清空实时导航缓存。源断线显示断开，源换代关闭旧浏览器订阅并提示重新连接。

## 实际修改文件

本轮本地仅修改 V 线 `vue3`：

- `backend/src/navigation/live.js`（新增）：设备级实时缓存、校验、静态 TF/动态时间缓存、快照请求。
- `backend/src/navigation/server.js`：真实设备授权、临时设备注册、真实 ROSLIB 只读会话。
- `backend/src/navigation/vizanti.js`：会话模式参数。
- `backend/src/navigation/client/rosbridge.js`：真实导航状态订阅。
- `backend/src/navigation/client/cleanscout.js`：真实地图缩放、A/B 箭头、实车状态上报。
- `backend/src/integrations/ros/edgeRelayHub.js`：v1 协商/分发、有界串行收包、只读拒控、断开清理。
- `backend/scripts/navigation-local.mjs`：专用 LAN 接收端，真实/模拟模式分开。
- `src/pages/navigation/index.vue`：实车状态、真实设备选择、图层缺项、地图信息和控制能力提示。
- `scripts/start-navigation.mjs`、`package.json`：`dev:robot -- --lan-host`。
- `tools/edge-readonly-stdin.py`（新增）：板端 V 包装器。
- `scripts/connect-navigation-board.py`（新增）：一次显式部署/注册/启动，不操作导航。
- `backend/scripts/navigation-live.test.mjs`（新增）：真实协议集成、顺序和 TF 缺失测试。
- `scripts/navigation-live.browser.mjs`（新增）：实车浏览器绘制验证，禁止 ROS 写入。
- `docs/V-3.0.2_CV_实车导航页面与箭头工具补充单.md`（新增）及本报告。

运行写入：本机工作台新增临时 EdgeDevice 记录；忽略目录内构建、浏览器临时资料及实车截图；板端 V 独立目录中的三个文件。未提交、推送或发布；未修改 A 的暂存区。

## 命令与结果

| 工作目录/对象 | 实际命令 | 退出码与结果 |
| --- | --- | --- |
| `vue3/backend` | `node --test scripts/navigation-live.test.mjs scripts/navigation.test.mjs scripts/workbench.test.mjs scripts/agent-local-http.test.mjs` | 0，24 项通过 |
| `vue3` | `node scripts/navigation-live.browser.mjs`（admin 密码由进程环境注入） | 0，真实地图及激光像素、A/B、完整 TF、无浏览器异常 |
| `vue3` | `node node_modules/@dcloudio/vite-plugin-uni/bin/uni.js build --mode navigation` | 0；Agent/local API 环境配置下完成构建 |
| `vue3` | `python -B scripts/connect-navigation-board.py --host <板端IP> --pc <PC私网IP> --port 3015` | 0；在修正接收校验后启动成功，未重启普通导航 |
| SSH 板端 | `rosnode info /edge_lan_readonly`、`rosnode list`（已 source ROS） | 0；仅日志发布，普通导航节点保留 |
| 项目根 | `git diff --check -- vue3/backend/src/navigation vue3/backend/src/integrations/ros/edgeRelayHub.js vue3/src/pages/navigation/index.vue vue3/backend/scripts/navigation-local.mjs` | 0；未跟踪新文件不属于该命令检查范围 |

过程中出现并修正：Action 状态消息合法空 frame_id 被初版空间消息校验拒绝，真实通道断开后修正，补测试，再显式启动；浏览器测试初版错误选择主页面 frame 而非 Vizanti iframe，定位修正后通过。初次 Python 部署脚本启动退出 0 不代表持续通信，持续通信由后续浏览器和 ROS 节点检查分别验证。

## 未验证/后续

- 实车移动中的地图/扫描对齐、全局/局部路径变化、带宽与负载长期测试、断网现场对照尚未做。
- 双代价图、可操作的初始位姿和目标箭头需要 C 的进一步接口；当前仅展示不可用入口，不能下发。
- Agent 本机聊天保留；本轮没有完成板端 Agent 持久服务与聊天/记忆 Edge 同步。
- 真实截图仅留本机忽略目录；本报告不附原始地图、坐标、凭证或原始工具流。最终验收由主人决定。
