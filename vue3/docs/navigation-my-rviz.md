# my.rviz 显示配置迁入说明

2026-12-29，codexB。基于本地 V-3.0.0 提交 `dba5a0a3`，仅修改 vue3；本次未提交、推送或连接实车。

来源为主人此前用 Linux Reader 导出的 `my.rviz`，SHA256：`96b2695947cc56177e089118d4f01d730d9a2be7fbb5d86b0298dbf672fc74eb`。没有改动源文件，也没有复制桌面窗口状态、地图或录包。迁入的是选定的显示参数，并非网页直接加载 RViz 插件。

重新启动 `npm run dev:navigation`，登录后进入导航工作台，左侧显示「my.rviz · 9 个图层」。新默认配置使用单独的浏览器缓存键，之前演示版的颜色、比例和布局不会覆盖它；之后自己的调整仍可保存。恢复入口：全局设置 → 恢复默认布局。

| 原配置 | 工作台默认设置 |
| --- | --- |
| 固定坐标系 / 背景 | `map` / `#303030` |
| Grid | 1 米间距，跟随固定坐标系；灰色近似原 0.5 透明度，取消原演示版细分网格 |
| Map | `/map`，map 配色，透明度 0.7，使用最新变换 |
| LaserScan | `/scan`，0.08 米方点；白色回退，见下方差异 |
| PoseArray | `/particlecloud`，`#ff1900` 红色箭头，长度约 0.3 米 |
| 两个 Path | `/move_base/TebLocalPlannerROS/global_plan`、`local_plan`；均为 `#19ff00` 绿色 |
| TF | 显示名称、坐标轴、连线，比例 1；显示当前流提供的坐标系 |
| 两个代价地图 | `/move_base/local_costmap/costmap`、`/move_base/global_costmap/costmap`；按原文件使用 map 配色和 0.7 透明度 |
| Orbit 焦点 | 保留 XY 焦点 `(1.9898398, -1.2547482)`；二维缩放初值 65 像素/米 |

原版 Vizanti 的 settings、grid、map、scan、posearray、path、tf 继续负责绘制；同一 map 组件复用三次，path 复用两次。前后端共用 `shared/navigation-profile.mjs`，图层名称、颜色、话题和默认设置集中维护。

## 明确的差异

- 原文件 LaserScan 启用了 **Intensity + rainbow**，虽然 Color 写着白色，桌面实际颜色取决于强度。当前原版网页扫描组件只支持固定颜色，因此使用白色回退，不能称为强度彩虹色复现。
- 网格半透明是颜色近似，网格范围由网页视口决定；路径使用原版固定 2 像素线宽。粒子箭头尺寸近似，三维轴半径和箭头分段不能逐项等同。
- Orbit 的透视、距离、pitch/yaw、Z 焦点和 Qt 面板布局不迁入二维页面。保留平面焦点不代表视角或真实定位已经对齐；「显示全图」用于查看当前模拟场景。
- `/initialpose`、`/move_base_simple/goal`、`/clicked_point` 等写工具不启用。尤其 RViz 的 launch 目标重映射不会自动作用于网页；未来控制接入仍需 `/drive/goal` 契约和单独授权。
- 这份 .rviz 保存话题和显示方式，**不包含实际地图数据**。真实场地图、AMCL 粒子、代价地图及其时间同步，仍需 A 提供只读数据接口。

## 新增图层的模拟数据

继续使用固定非对称墙体。新增 24 个定位粒子；全局代价地图为 map 坐标全量快照，局部代价地图为 odom 坐标的 4×4 米滚动窗口，2 Hz 更新。两张代价地图均由相同墙体生成合成膨胀代价，不冒充实际导航规划器结果。

TF 增加 imu_link 和四轮示例帧，使原配置的 9 个坐标系均可展示；这些偏移是测试夹具，不代表底盘标定。连接仍限于 9 个白名单话题，拒绝 publish 和任意服务。重连重新提供底图、全局代价地图及静态 TF。

## 文件与验证

本轮文件清单（均相对 vue3，共 17 个）：

- `shared/navigation-profile.mjs`
- `backend/src/navigation/layout.js`
- `backend/src/navigation/fixture.js`
- `backend/src/navigation/server.js`
- `backend/src/navigation/vizanti.js`
- `backend/src/navigation/client/persistent.js`
- `backend/src/navigation/client/zh-cn.js`
- `src/pages/navigation/index.vue`
- `backend/scripts/navigation.test.mjs`
- `scripts/navigation.browser.spec.mjs`
- `docs/navigation-m1.md`
- `docs/navigation-my-rviz.md`
- `docs/releases/V-3.0.0/navigation-my-rviz.png`
- `docs/releases/V-3.0.0/navigation-live.png`
- `docs/releases/V-3.0.0/navigation-disconnected.png`
- `docs/releases/V-3.0.0/navigation-stale.png`
- `docs/releases/V-3.0.0/navigation-settings-zh.png`

验证记录：

- `npm run test:navigation`（backend）：9/9，退出码 0。覆盖固定墙面扫描、粒子中心、局部/全局代价栅格对齐、9 路订阅、重连快照、鉴权与只读拒绝。
- `npm run test:navigation:browser`（vue3）：5/5，最终退出码 0。重新构建 H5；全部 10 个中文设置窗口；旧缓存隔离；三张地图、粒子画布实际像素、图层开关、静态 TF 和重连。五项断言完成后，Windows 测试服务退出等待未结束；核实本轮进程身份并经授权用 `taskkill /PID 23120 /T /F` 清理（退出码 0），测试主进程随后正常结束。此结果不代表测试服务自动收尾问题已修复。
- `npm run test:chat-store`（vue3）：5/5，退出码 0。
- `npm run test:chat`（backend）：18/18，退出码 0；仅隔离本地数据库和测试桩。
- `npm run build:h5`（vue3）：退出码 0。构建提示 Browserslist 数据较旧，未为本次配置迁入升级依赖。
- `git diff --check -- vue3`、`git diff --cached --name-only`：退出码 0，暂存清单为空。其他线路和语音代理的已有工作保留。

开发期间新增测试发现并修正了两处问题：等价坐标的浮点尾差导致合成代价取整相差 1；原版组件将透明度保存为字符串，测试改为比较其数值。初次对应测试退出码为 1，修正后重新验证。

待验证：实车数据、强度着色、三维视角等同、真实地图对照与生产传输。本轮仅交本地显示配置和合成流验证结果。

![my.rviz 二维显示配置](releases/V-3.0.0/navigation-my-rviz.png)

## 照片反馈后的侧栏修复（2026-12-29）

在实际运行的 5178 开发入口复现：1680×800 窗口下，九个图层按钮被 flex 压至约 6.5 px，而文本行高是 28 px，uni-button 的溢出裁切让文字只剩细线。侧栏子项现在禁止收缩，图层按钮最小高 32 px；不足的空间通过侧栏滚动访问。工具栏也保持自身高度。

照片中的地图空白另有原因：原导航服务未重启，Node 仍使用旧资源路由，新的 `profile.js` 请求返回 404。核实 3013/5178 的导航启动进程后，定向停止旧服务并重新运行 `npm run dev:navigation`，实际页面恢复「模拟数据在线」，未出现页面脚本错误。没有连接实车。

本次实际修改：`src/pages/navigation/index.vue`、`scripts/navigation.browser.spec.mjs`、新增 `scripts/navigation.dev.playwright.config.mjs`、`docs/navigation-m1.md`、本说明；更新上文五张浏览器截图，新增 `docs/releases/V-3.0.0/navigation-sidebar-fixed.png`。没有修改后端业务逻辑、其他线路或语音代理，没有提交或发布。

- `npx playwright test --config scripts/navigation.dev.playwright.config.mjs`：6/6，退出码 0，36 秒，正常退出。直接验证刚重启的 5178 开发服务与 Vite 代理；包含原五项检查和新增侧栏回归。覆盖 1680×800、1366×600、1024×600、800×600；逐个验证九个按钮的文字边界、滚动可达性及末项图层开关。初次新增断言因浏览器滚动取整造成按钮外框超出 0.1875 px 而失败（退出码 1），修正为文字严格可见、外框允许 1 px 取整后通过。
- `npm run build:h5`：退出码 0。
- `git diff --check -- vue3`、`git diff --cached --name-only`：退出码 0，暂存清单为空。

边界：浏览器缩放导致的可用空间减小以不同 CSS 视口尺寸覆盖；本轮未逐项测试操作系统 DPI 或浏览器缩放菜单。后端及聊天逻辑未改，沿用前节验证结果。

![较矮窗口中修复后的侧栏与地图](releases/V-3.0.0/navigation-sidebar-fixed.png)
