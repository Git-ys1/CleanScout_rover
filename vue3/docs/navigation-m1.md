# V-3.0.0 · Vizanti ROS1 导航工作台（M1）

本轮在原 main 工作区、`vue3/` 内实现；M1 开工车端基线 C-6.0.3 / `50f8e572`。2026-12-29 按主人要求补充中文适配与交互优化，并仅对 V 线本轮文件作本地 Git 保存。只读模拟工作台，未接车、未发布，交负责人验收。

## 打开与退出

在 PowerShell 中运行：

```powershell
Set-Location F:\Project\CleanScout_rover\vue3
npm run dev:navigation
```

打开 <http://127.0.0.1:5178>，使用本地模拟账号 `nav-demo`、密码 `navigation-demo` 登录，从设备概况点击「导航工作台」。普通本地预览现在保存在 `.runtime.local/workbench/`，重启保留账号与聊天；自动测试仍使用临时隔离数据库。`nav-denied` 使用相同演示密码，可观察权限不足状态。不要把这些演示账号用于部署。

退出工作台用左上角「设备概况」；停止整个本地服务，在启动终端输入 **exit 后回车**，或按 **Ctrl+C**。只监听回环地址 5178 / 3013，不占用既有 5173 / 3000。端口被占用即报错，不寻找或终止其他进程。启动不读取 backend/.env；普通预览使用 `.runtime.local/workbench/` 内的本地数据库和签名密钥；首次可通过 `CLEANSCOUT_ADMIN_PASSWORD` 初始化 admin，此后不会覆盖其密码。测试才在 backend/.test-tmp/navigation-* 创建临时数据库并于退出清理。两者均被 Git 忽略。详见 [工作台与账号更新](releases/V-3.0.1/report.md)。

初次复现依赖（本次环境已具备）：

更新 `backend/src/navigation/` 或 `shared/navigation-profile.mjs` 后，需要在启动终端输入 `exit` 并重新运行 `npm run dev:navigation`；Vite 的前端热更新不会重载 Node 后端。仅刷新页面可能把新页面配到旧资源接口，导致地图空白。

```powershell
python scripts/fetch-vizanti.py
npm ci --ignore-scripts --cache .vendor/npm-cache
Set-Location backend
npm ci --cache ../.vendor/npm-cache
npx --no-install prisma generate
Set-Location ..
```

取源脚本只接受固定提交和固定归档 SHA256，已存在依赖时停止，避免覆盖本地文件；不自动重试。上游代码位于被忽略的 `.vendor/vizanti`，没有嵌套 Git。重新取源前应由维护者明确处理旧目录。浏览器测试使用已安装的 Microsoft Edge，不自动下载浏览器。

## 实际接入

当前默认显示配置已迁入主人提供的 **my.rviz**，包含粒子云和双代价地图，仍使用模拟数据。参数对照、兼容差异和本次验证见 [my.rviz 迁入说明](navigation-my-rviz.md)。以下 M1 说明保留原始实现背景。

- **现有 Vue3 页面**：H5 专属路由 `pages/navigation/index`；原登录与设备概况入口。同源 iframe 承载原版 Vizanti。外层提供模拟标识、设备授权、连接/过期状态、跟随、显示全图、全屏、图层开关和退出。
- **现有 Express**：`/api/navigation/devices`、`/sessions` 创建/查询/删除受控会话；`/navigation/<id>/` 为受保护视图；同路径 `/ws` 为模拟 ROS 消息通道。没有车端连接地址或通用 ROS 转发接口。
- **原版绘制**：map、scan、path×2、TF、posearray、grid 与 settings。地图 Worker、Canvas、坐标变换、缩放平移均来自固定版本 Vizanti。外层仅控制视口跟随和 Canvas 可见性。
- **中文适配**：8 个原版设置窗口、按钮、参数说明、动态状态与原生确认框中文化。顶部图标附中文名称，可用键盘打开；窗口有关闭按钮，Esc 返回。只翻译界面文字，ROS 话题、坐标系、消息类型和选项值保留原样。上游源文件不修改，适配代码位于 `backend/src/navigation/client/zh-cn.js` 与 `cleanscout.css`。
- **最小查询协议**：只支持白名单话题 subscribe/unsubscribe，以及 `/rosapi/topics`。拒绝 publish、advertise、参数/节点/地图管理、其他 service、未知话题/类型、二进制和非法 JSON。没有 `/initialpose`、`/drive/goal`、`/cmd_vel` 或停车写通道。
- **权限边界**：只有 `NAV_SIM_ENABLED=true` 且在 `NAV_SIM_USERS` 中的账号（或管理员）可看唯一虚拟设备 `sim-lab-001`。这不是既有真实设备 ACL 的替代；项目目前没有用户—真实设备绑定表。默认不开启模拟服务，也不会自动把真实设备断流替换成模拟数据。

会话使用现有 Bearer 身份创建，iframe/WS 使用独立 HttpOnly、SameSite=Strict、限定 Path 的 Cookie；URL 不含 JWT 或 Cookie 密钥。服务端每秒复查用户停用、授权、系统维护和会话有效期。每用户最多 3 个会话、全局最多 100 个、每会话一个 WS，15 分钟有效。退出即删除，断线由用户明确点击「重新连接」，不后台自动重试。动态流按 10 Hz 生成当前帧，发送缓冲超过 128 KiB 时丢弃，队列不回补历史；每话题只有一份订阅。

## 夹具与对齐判据

完全合成的 120×80 栅格，0.1 m/格，原点 (−3, −2) m。墙体轮廓：(-2,-1) → (7,-1) → (7,2) → (5,2) → (5,5) → (-2,5)。不使用真实场地地图或录包。

16 秒确定性循环：机器人先沿 +x 平移 2 m，再旋转 +90°，沿 +y 平移 2 m，最后回到起点。`map→odom` 为 (0.4,0.3)，`base_link→laser` 为 (0.25,0)，验证非重合坐标系。360 束激光由固定墙体射线相交计算，保留每第 53 束的 null 无效位置。TF 先于同时间戳的扫描发送，全局路径在 map，局部路径在 base_link。

后端几何测试在初始、平移后、90° 转向后、继续平移后逐束检查固定墙面。浏览器直接检查**原版 scan Canvas 像素**相对独立墙体投影的位置（考虑点半径与像素量化，容差 5 px），并检查 +x 向右、+y 向上、1 m 对应当前 view.scale 像素。此判据只证明该合成流；不能证明真实扫描滚动采样、时钟漂移和缺 TF 时精度。

原版 TF 使用 16 项最近时间戳缓冲，缺失时可能回退最新变换。M1 同戳有序发送可以验证几何；M2 必须增加时间偏差上限、缺 TF 丢弃、静态快照重取和跨时钟验证，不能把原版回退当作实车精确同步。

## 测试入口

```powershell
# vue3/
npm run build:h5
npm run test:chat-store
npm run test:navigation:browser
# 已重启并运行 dev:navigation 时，额外验证真实开发入口及 Vite 代理
npx playwright test --config scripts/navigation.dev.playwright.config.mjs
# vue3/backend/
npm run test:navigation
npm run test:chat
```

新增导航测试自行建立本地临时 DB。浏览器测试先重新构建 H5，再由独立回环端口 5179 同源提供构建页面和模拟后端；每次加载最新代码，不复用 5178 上已有的预览服务，retries=0。测试构建设置 CI=1，关闭 uni-app 的更新查询；占用测试端口即停止。Windows 沙盒可将 TEMP、TMP 指向本项目 `.test-tmp`，避免使用其他目录的 Playwright 缓存。聊天回归采用原测试的临时 DB 和本地 upstream stub；本次执行另设置 ROS_ENABLED=false、ROS_TRANSPORT=mock、ASR_ENABLED=false、OPENMV_ENABLED=false、EDGE_RELAY_ENABLED=false、CAMERA_INGEST_ENABLED=false。

测试结果、截图、未验证项及本轮实际文件清单见 [M1 调查与验证报告](releases/V-3.0.0/report.md)。上游与所带库的声明见 [许可证清单](releases/V-3.0.0/THIRD_PARTY_NOTICES.md)。

## 后续生产接入条件

本轮不提供发布动作。生产需要既有 H5 与 Express 同域反向代理 `/api/navigation`、`/navigation`（含 Upgrade），保留 Host/Origin；TLS 对外 HTTPS，适配器自动选 WSS。Cookie 应启用 Secure。不得直接公开 rosbridge 或 ROS Master。生产设备授权、真实数据传输、TLS 代理行为另行联调验收。

给 A 的接口申请见报告表格。本阶段可完全离线于实车继续模拟，暂不申请任何运动控制能力。
