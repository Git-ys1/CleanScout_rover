# V-3.0.0 / M1 本地交付报告

初次实现：2026-12-28；中文优化与本地保存：2026-12-29。实施：codexB / V 线。M1 开工基线为 main、C-6.0.3 `50f8e572`；本次整理时 main 已前进至 C-6.0.4 `4e45ef48`，保留 A 的提交和未提交工作。**本报告提供实现与本地验证证据，最终验收由负责人决定。**

## 12 月 29 日中文与交互补充

本次按主人要求保存为 V-3.0.0，仅提交本轮 `vue3/` 内的具体文件。没有把整个 vue3 无差别暂存：A 的三个语音脚本、现有 `vue3/data/`、依赖、构建产物和本地临时数据均排除；没有推送、标签、部署或车端操作。

**原版与自研的边界**：原版来源是 [MoffKalast/Vizanti ROS1 固定提交 1eb2d3b](https://github.com/MoffKalast/vizanti/tree/1eb2d3b158a1aeab445440ec9d90dcdb6b2acafb)。地图、激光、路径、TF、网格、位姿箭头、地图 Worker 和画布交互使用其真实代码；Vue 外层工作台、登录会话、受限传输、模拟夹具与中文适配由本项目新增。当前是按 M1 范围集成的原版只读图层，尚未接入原版全部控件或实车导航控制。

- 全局设置、米制网格、地图、激光、全局/局部路径、TF、机器人朝向共 8 个窗口中文化，包含参数说明、动态状态、配置导入导出与确认提示。
- 顶部图标加中文名称，路径窗口区分全局/局部；支持 Enter/空格打开、关闭按钮与 Esc 返回焦点。保留原版图标刷新话题/坐标列表的事件。
- 增加使用说明与固定版本源码入口；地图视图区仍使用原版渲染。ROS 话题、坐标系、消息类型和下拉选项内部值不翻译。
- 上游 `.vendor/vizanti` 不修改；汉化和样式适配独立维护，退出时清理观察器与键盘监听。
- 浏览器回归改为每次构建 H5，以独立的 `127.0.0.1:5179` 同源提供页面和隔离模拟后端，避免复用未重启的旧预览服务。测试构建禁用更新查询，测试不自动重试。

![中文原版地图参数](navigation-settings-zh.png)

验证过程遇到并处理了：沙盒默认临时缓存权限失败；复用旧后端导致新增资源无法加载；独立开发服务自动启动超时（手动终端启动成功，未确认超时根因，改用构建产物回归）；测试启动相对路径错误；生产压缩改变函数名导致旧资源计数探针失效；原版部分图标用 object、部分用 img，且刷新事件挂载位置不同。最终结果见测试表，不把上述中间失败作为成功证据。

## 可看到的结果

现有登录 → 设备概况 → 导航工作台已经连通。页面运行固定 ROS1 版本的真实 Vizanti：地图、动态雷达、全局/局部路径、机器人箭头、TF、米制网格；可操作原版图层设置、缩放、拖动、跟随、全图、全屏、开关图层、刷新和返回。全程标注「模拟数据 · 不控制实车」。

![原版 Vizanti 动态地图](navigation-live.png)

断线和数据过期分别可复现，地图保留最后画面并明确提示过期，不把断流静默切成新的“在线”来源。

![断线状态](navigation-disconnected.png)
![连接仍在但没有新数据](navigation-stale.png)

## 启动与退出

```powershell
Set-Location F:\Project\CleanScout_rover\vue3
npm run dev:navigation
```

浏览器打开 <http://127.0.0.1:5178>。本地模拟账号 **nav-demo / navigation-demo**；登录后在设备概况进入导航工作台。账号和数据库每次启动重新创建，禁止用于生产。退出服务：启动终端输入 `exit` 回车；也可 Ctrl+C。

入口启动现有 Express 和 uni-app，端口为 3013 / 5178，仅监听回环。测试数据库和上传目录在 backend/.test-tmp/，明确禁用板端、相机、ASR、OpenClaw 外联，不读取 backend/.env。没有创建第二套前后端或持久业务账号。完整复现与安装步骤见 [导航工作台说明](../../navigation-m1.md)。

## 最终测试结果

| 实际命令 | 目录 | 退出码 | 结果与证据范围 |
| --- | --- | --- | --- |
| `python scripts/fetch-vizanti.py` | vue3 | 0 | 首次获取固定 ROS1 归档；记录 SHA256，后续取源脚本强制匹配该摘要。无嵌套 Git |
| `npm install --save-dev --save-exact @playwright/test@1.66.1 --ignore-scripts --no-audit --no-fund --cache .vendor/npm-cache` | vue3 | 0 | 新增 3 个测试依赖；锁文件只保留 Playwright 的 46 行新增，既有版本未变 |
| `npm ls @playwright/test playwright playwright-core --depth=2` | vue3 | 0 | 三个包均为 1.66.1 |
| `npm run build:h5` | vue3 | 0 | H5 构建完成；本次显式设置 VITE_API_BASE_URL=/api、VITE_WS_BASE_URL=ws://127.0.0.1:3013 |
| `npm run test:chat-store` | vue3 | 0 | 5 项：原 Pinia 聊天、图片、超时及退出登录隔离 |
| `npm run test:chat` | vue3/backend | 0 | 18 项：原认证/图片/会话持久化/上游失败处理；上游为本地 stub，临时 Prisma DB |
| `npm run test:navigation` | vue3/backend | 0 | 8 项：几何夹具、权限、静态资源、WS 白名单、重连、撤权及既有三类 WS 分流 |
| `npm run test:navigation:browser` | vue3 | 0 | 4 项，Edge headless，1440×940；含重新构建 H5、八个中文窗口、键盘操作、选项值/话题/坐标系保持、几何与生命周期；retries=0 |
| `node scripts/start-navigation.mjs`，终端输入 `exit` | vue3 | 0 | 正常启动和退出；退出后 3013/5178 监听数为 0，本次临时数据库目录已删除 |
| `git diff --check -- vue3` | 项目根目录 | 0 | 无空白错误；保留原有 CRLF/LF 提示 |

聊天命令另显式设置 ROS_ENABLED=false、ROS_TRANSPORT=mock、ROSBRIDGE_URL=ws://127.0.0.1:1、ASR_ENABLED=false、OPENMV_ENABLED=false、EDGE_RELAY_ENABLED=false、CAMERA_INGEST_ENABLED=false。导航后端回归中的 agent/相机/Edge 接入均为同进程测试创建的回环客户端与临时身份，用于验证原 handler 的认证握手，没有登录或访问真实设备。

12 月 29 日重新执行构建、导航后端 8 项、浏览器 4 项、聊天状态 5 项、聊天后端 18 项，退出码均为 0。浏览器命令前设置 `$env:TEMP = 'F:\Project\CleanScout_rover\vue3\.test-tmp'; $env:TMP = $env:TEMP`，缓存保持在项目内。最终四张截图均为此次中文界面的合成数据实拍。

开发过程中曾出现资源路径偏移、Express 默认忽略 `.vendor` 静态文件、上游静态 TF 默认 queue_length=10、uni-app 的输入/按钮不是原生 placeholder/role 选择器等问题。已分别修正受限资源路径、白名单资源读取、静态 TF 队列适配和测试定位器。先前失败轮次不作为交付结果；上表记录修正后的执行结果。测试未配置自动重试。

构建仍有既有 caniuse-lite 数据陈旧、uni-app 更新提示；开发代理在 Node 24 下有 util._extend 弃用提示。这些没有阻断本次构建与测试，本轮未进行无关依赖升级。

## 关键验项与边界

| 验项 | 实测结果 |
| --- | --- |
| 原点、坐标方向、尺度 | 合成地图原点 (−3,−2)、0.1 m/格、120×80；原版 view 投影验证 +x 向右、+y 向上，1 m 对应 view.scale 像素 |
| 平移与 90° 转向后墙面不漂移 | 后端在 tick 0/40/80/100 验证全部有效束仍落在同一组墙面；浏览器检查原版 scan Canvas，5 px 容差外像素数为 0 |
| 原版实际绘制 | map/scan/global_path/local_path 状态正常，地图 Worker 正常；截图是浏览器运行结果 |
| 用户交互 | 全屏进入/退出、拖动、滚轮、跟随、显示全图、激光图层开关实测；原版工具条保留 |
| 数据中断 | 保持 socket 存活而拦截接收数据后，1.5 秒阈值显示过期；恢复接收可回到在线；显式断 socket 显示断线 |
| 重连 | 用户主动点重新连接，创建新 iframe/会话，底图与静态 laser TF 恢复；每连接 7 个话题，重复 subscribe 不增殖；不排队补发历史帧 |
| 刷新与重复进出 | 刷新和两次再进入均可用，单个 iframe；退出后服务端会话查询 404，父页导航 message 监听器和定时器从各 1 个归零 |
| 浏览器生命周期证据 | Chromium 在 iframe 销毁/刷新时可能不给旧 Playwright WS 对象发 close 观察事件；因此以真实服务端会话删除/关闭分支、frame 销毁及父页资源计数交叉验证，没有把工具观察标志当作连接状态 |
| 认证与权限 | 未登录 HTTP/WS 拒绝；未授权用户/其他设备/跨域 Origin 拒绝；资源必须带会话 Cookie；用户禁用、系统维护会关闭流 |
| 写操作拒绝 | 任意 publish/advertise/非白名单 service/错误 topic 或 type/非法 JSON/二进制/超长帧被拒绝，关闭码 1008 或 1009 |
| 既有服务 | 原登录与聊天回归通过；agent、camera、Edge 的原认证握手仍分别在 /ws/agents、/edge/camera、/edge/ros 工作；未覆盖硬件链路 |

模拟数据体积：完整 map JSON 25,160 B；tick 80 的各动态消息按 10 Hz 序列化计算约 112,450 B/s，不含 TCP/TLS 开销。这是本夹具的字节估算，不是实车或公网吞吐实测。

## 实际改动文件与 diff 摘要

以下路径均相对 `vue3/`。原有跟踪文件 9 个：

- `.gitignore`：忽略上游依赖目录 `.vendor/`。
- `package.json`、`package-lock.json`：本地导航启动、浏览器测试命令和固定 Playwright 开发依赖。
- `backend/package.json`：导航后端测试命令。
- `backend/src/app.js`：挂载独立导航 API/视图 router。
- `backend/src/server.js`：新增 navigation WS upgrade handler，保留既有三个 handler。
- `src/pages.json`：仅 H5 新增导航页面。
- `src/pages/index/index.vue`：设备概况新增入口，不改原控制逻辑。
- `vite.config.js`：同源 /api 和 /navigation（含 WS）代理。

新增实现与测试文件：

- `backend/src/navigation/fixture.js`：固定墙体、栅格、LaserScan、TF、两种坐标系路径。
- `backend/src/navigation/layout.js`：受限的原版图层默认布局。
- `backend/src/navigation/server.js`：会话/ACL/Cookie/只读模拟 WS。
- `backend/src/navigation/vizanti.js`：受限模板接口、原版资源及最小补丁。
- `backend/src/navigation/client/rosbridge.js`：ROSLIB 同源只读连接。
- `backend/src/navigation/client/persistent.js`：命名空间配置、受限配置恢复。
- `backend/src/navigation/client/cleanscout.js`：父页状态、视口跟随与资源释放。
- `backend/src/navigation/client/zh-cn.js`、`cleanscout.css`：原版窗口中文化、图标文字、键盘与关闭交互；保留数据标识和上游刷新事件。
- `backend/scripts/navigation-local.mjs`：隔离本地环境、临时 DB、原 handler 回归宿主。
- `backend/scripts/navigation.test.mjs`：后端几何、鉴权与协议测试。
- `src/pages/navigation/index.vue`：H5 工作台。
- `scripts/fetch-vizanti.py`：固定提交与摘要的取源脚本。
- `scripts/start-navigation.mjs`：启动现有前后端、退出及清理。
- `scripts/navigation.playwright.config.mjs`、`scripts/navigation.browser.spec.mjs`：浏览器配置与验项。

新增交付文件：

- `docs/navigation-m1.md`
- `docs/releases/V-3.0.0/report.md`
- `docs/releases/V-3.0.0/THIRD_PARTY_NOTICES.md`
- `docs/releases/V-3.0.0/licenses/Vizanti-BSD-3-Clause.txt`
- `docs/releases/V-3.0.0/licenses/ROSLIB-BSD.txt`
- `docs/releases/V-3.0.0/licenses/Quaternion-MIT.txt`
- `docs/releases/V-3.0.0/navigation-live.png`
- `docs/releases/V-3.0.0/navigation-disconnected.png`
- `docs/releases/V-3.0.0/navigation-stale.png`
- `docs/releases/V-3.0.0/navigation-settings-zh.png`

另有被忽略的依赖/验证产物：`.vendor/vizanti/`、`.vendor/npm-cache/`、node_modules 中的测试依赖、dist/build/h5/、前后端 .test-tmp/。临时检查脚本与运行记录不列入交付源码。

开工已有的 .vscode、OrangePi 机械臂配置/适配器、vue3/tools/orangepi-yolo-agent/ 三个语音文件及仓库根 docs 草稿均保留原状，不纳入本轮暂存。只有原工作树 main；按主人更正已撤除最初建立的空工作树和临时分支。12 月 28 日 M1 初次实现未提交；12 月 29 日按主人新指令只作本轮 V 线文件的本地 Git 保存，未推送、打标签或部署。

## 给 A 的下一阶段数据申请

以下是申请冻结的数据契约，**不是声称公网接口已存在**。方向均为 C → V，只读；不要求 A 立即改车或开启端口。脱敏样例表示字段形状，真实样例须由负责人安排提供。

| 方向 / 数据 | 类型与脱敏样例 | 坐标与时钟 | 建议频率与带宽边界 | 过期、失败反馈 | 能否继续模拟 |
| --- | --- | --- | --- | --- | --- |
| C→V /map | nav_msgs/OccupancyGrid；`{header:{frame_id:"map",stamp},info:{resolution,width,height,origin},data:[-1,0,100]}`，另加 mapVersion | 保留原点完整位姿；ROS stamp + 接收时刻 | 连接/版本变化时全量快照；先申请 ≤16 MiB 快照上限，按实际尺寸协商 | 缺块、版本跳变或重连先重取全量；不可用反馈 map_unavailable | 是 |
| C→V /tf、/tf_static | tf2_msgs/TFMessage；`{transforms:[{header,child_frame_id,transform}]}` | map→odom→base_link→laser，实际 frame 别名表；ROS 时间是否 use_sim_time、时钟来源与偏差 | 动态建议 10–20 Hz，静态连接时快照；V 聚合为 /vizanti/tf_consolidated | 缺链/超时反馈 tf_missing/tf_stale，丢弃无法对时的扫描；不伪造对齐 | 是 |
| C→V /scan | sensor_msgs/LaserScan；`{header,angle_min,angle_increment,time_increment,scan_time,range_min,range_max,ranges}` | 确认 laser 帧、stamp 对应首束/末束约定，保留无效束位置 | 首轮 5–10 Hz；保留 beam 数，按实际 JSON/二进制体积协商 256 KiB/s 动态预算，不能只发 12 桶摘要 | >1.5 s 无新扫描提示过期；限流只留最新帧；反馈 scan_unavailable | 是 |
| C→V /odom、/amcl_pose | nav_msgs/Odometry、geometry_msgs/PoseWithCovarianceStamped；`{header,pose:{pose,covariance}}` | odom 与 map 分清，完整 yaw/四元数及协方差；同一 ROS 时间域 | 位姿 10 Hz；协方差可随消息 | 定位无效/TF 不连通明确反馈 localization_unavailable；里程计不冒充地图定位 | 是 |
| C→V /move_base/TebLocalPlannerROS/{global_plan,local_plan} | nav_msgs/Path；`{header,poses:[{header,pose}]}` | 每条路径及各 pose 的 frame/stamp，确认实际话题名称 | 路径变化触发，最高 5 Hz；确认最长点数与上限 | 空路径代表清除；旧规划不能继续当当前规划，反馈 planner_unavailable | 是 |
| C→V 粒子云、双代价地图、/move_base/status | geometry_msgs/PoseArray、nav_msgs/OccupancyGrid、actionlib_msgs/GoalStatusArray；标准 ROS1 结构 | map/odom/局部窗口各自原点；goal ID 和 stamp | M2 先低频回放，栅格增量需序列号及全量恢复协议 | 丢增量重取；status 到达不代表机器人到位 | 是 |
| C↔V 只读传输与身份 | 设备 ID、schemaVersion、streamEpoch、seq、sourceStamp、receivedAt、错误码；由 C 确认脱敏样例 | 设备时钟 + 服务端接收时钟；重启 epoch 改变 | 设备主动出站的受控链路；限制帧大小、设备授权和总带宽，不开放通用 rosbridge | 心跳/鉴权失败/重连静态快照/队列丢弃规则需冻结 | 是 |

M3 前不申请控制入口。后续目标必须是 `/drive/goal`，不能照搬 Vizanti 的 `/move_base_simple/goal`；定位、目标、取消、停止分别定义，取消语义还需 C 线提供。当前页面没有远程停车或发车能力。

## 未验证事项

- 香橙派、真实地图/扫描与 my.rviz 同时对照，端到端时间误差、带宽、丢帧及定位精度。
- HTTPS/WSS 反向代理、生产设备 ACL、多用户负载和长时间运行；当前仅本地回环验证。
- 移动端、App、小程序及 Firefox/Safari；本轮浏览器为 Windows Edge。
- 真实 agent、摄像头与 Edge 数据链路。回归证明认证握手分流和现有聊天逻辑，不能替代硬件联测。
- 上游 TF 最近时间戳回退的实车精度。M1 使用同戳有序合成数据，M2 必须增加缺 TF/时间偏差拒绝策略。

本轮无尚未修复的本地 M1 测试失败；上述外部能力不纳入本次本地结果，等待负责人安排下一阶段。
