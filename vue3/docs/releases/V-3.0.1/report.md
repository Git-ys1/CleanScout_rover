# V-3.0.1 工作台界面、账号管理与流式聊天 · 本地交付记录

日期：2026-12-30。状态：实现与本地验证完成，交主人验收；未提交、未推送、未发布。变更仅在 `vue3/`，CarbonRag 只读参考，未连接香橙派、未操作硬件。工作区内 A 的车端、语音工具等并行修改未纳入本轮修改。

## 实际使用

本地工作台：<http://127.0.0.1:5178>。管理员账号 `admin` 已按主人指定密码初始化，密码不写入源码和本报告。可创建用户、重置密码、切换角色、停用、启用、删除账号。删除需要输入完整用户名确认，不能删除、停用或降级自己，服务端保护最后一位有效管理员。

后续启动：在 `vue3` 运行 `npm run dev:navigation`。预览后端监听回环 3013，网页监听回环 5178；启动时关闭真实设备接入和模型调用，聊天显示“模拟链路”，导航仍为只读模拟数据。不能把这个启动器直接当作香橙派联调或生产入口。

普通预览使用 `.runtime.local/workbench/` 持久化账号、聊天和签名密钥；目录已被 Git 忽略。首次可用环境变量 `CLEANSCOUT_ADMIN_PASSWORD` 创建 admin，已有 admin 不会被覆盖，也不会在重启时复活已删除的演示用户。测试仍用独立临时数据库。已实测完整退出、重新启动后管理员及临时创建的普通用户仍能登录，随后删除了验证账号。

## 界面与 CarbonRag 的融合

- 工作台采用固定侧栏、统一留白和简洁卡片。概况优先展示设备状态，视觉、音频与传感器收进可展开面板；保留既有设备组件与控制逻辑。
- 聊天使用居中的阅读区和底部输入区，工具按需展开；支持 Enter 发送、Shift+Enter 换行、中文输入法组合状态、增量回复、停止等待和失败保留输入。用户上翻阅读时不强制拖回底部。
- 账号页增加搜索、分页、创建与编辑弹窗、密码重置和删除确认。普通用户不显示管理员入口，直接请求管理接口仍被后端拒绝。
- 手机端提供横向导航及“我的”入口，输入框保持在视口内。浏览器实际检查了 1366×600、800×600、390×844；原导航左侧可读性另有独立回归。
- 消息以安全文本节点呈现，支持段落、标题、代码块，不执行模型返回的 HTML；并非完整 Markdown 编辑器。

只读参考 CarbonRag 的 `frontend/src/layouts/AppShell.tsx`、`frontend/src/pages/AdminPlaceholderPage/index.tsx`、`frontend/src/services/sessions.ts`、`frontend/src/services/sse.ts`、`backend/app/session/streaming.py` 及其账号/前端规范。融合的是侧栏布局、用户管理流程和流事件处理思路；实现保持 CleanScout 的 Vue3/uni-app、Express、Prisma 与 JWT，不迁移 CarbonRag 的 React/FastAPI、Cookie 登录体系、知识库模块或额外角色层级，也没有引入其自动重试。

## 后端行为

新增 `POST /api/chat/stream`，沿用现有登录鉴权、服务可用性检查和图片上传校验。事件为 `status`、`delta`、`done`、`error`；`done` 仅在完整回复及聊天记录事务提交后发送。UTF-8 按字节解码，支持 CRLF 和分片边界。请求沿用原 requestId 去重及用户隔离；断流、取消不记为成功，前端标记未完成并保留输入。

Agnes 适配器在流模式下请求上游 SSE，将正文增量转发，不转发推理字段。已有普通 JSON 调用保留。香橙派 Agent/OpenClaw 当前接口返回完整结果，页面明确显示等待完整回复，不拆字伪装流式。“停止等待”只取消当前网页等待及可取消的模型请求，不能解释为硬件急停或已经撤销车端动作。

账号新增 `authVersion`；重置密码、修改角色或启用状态使旧 JWT 失效。现有导航会话也通过保存的登录令牌复查权限。聊天长连接定时复查，持久化前还在事务中比对版本，覆盖回复过程中重置密码的情况。删除账号级联清除聊天及请求记录；不声称已经物理擦除历史上传文件。密码继续使用 bcrypt，管理接口不返回密码散列。

已有其他环境使用本轮后端前，需在相应环境运行 Prisma 客户端生成和数据库迁移：`npx --no-install prisma generate`、`npm run prisma:migrate:deploy`。本轮只迁移预览/测试数据库，未修改线上数据库，也未给其他环境自动创建管理员。

## 验证记录

以下为本轮最终相关验证；失败的早期浏览器尝试已定位并修复，包括账号页初始化顺序、测试定位 uni-app 输入框的方法、非 TabBar 页面调用 hideTabBar。未采用自动重试，测试配置 `retries=0`。

| 工作目录 | 命令或验证 | 最终结果 / 退出码 |
| --- | --- | --- |
| `vue3` | `npm run build:h5` | 构建完成 / 0 |
| `vue3/backend` | `npx --no-install prisma generate` | 客户端生成完成 / 0 |
| `vue3/backend` | `npm run test:workbench` | 11 项 / 0 |
| `vue3` | `npm run test:workbench:browser` | 2 项；自动重新构建，在 5179 启动独立测试后端 / 0 |
| `vue3` | `npx --no-install playwright test --config scripts/navigation.dev.playwright.config.mjs` | 6 项，实际 5178 开发入口、my.rviz 图层与原版 Vizanti / 0 |
| `vue3` | `npm run test:chat-store` | 5 项 / 0 |
| `vue3/backend` | `npm run test:chat` | 18 项 / 0 |
| `vue3/backend` | `npm run test:navigation` | 9 项 / 0 |
| 项目根目录 | `git diff --check -- vue3` | 无空白错误 / 0；有 CRLF 转 LF 提示 |
| 本地 API | PowerShell `Invoke-RestMethod` 登录、创建测试用户，预览终端输入 `exit`，不传初始化密码再次运行 `npm run dev:navigation`，再次登录并删除测试用户 | 管理员及新用户跨进程重启保留 / 0 |

Windows 浏览器测试将 `TEMP`、`TMP` 指向 `vue3/.test-tmp`。聊天旧回归执行前显式设置 `ROS_ENABLED=false`、`ROS_TRANSPORT=mock`、`ASR_ENABLED=false`、`OPENMV_ENABLED=false`、`EDGE_RELAY_ENABLED=false`、`CAMERA_INGEST_ENABLED=false`、`AGENT_WS_ENABLED=false`。

新增后端测试覆盖未登录及普通用户拒绝管理操作、重复创建、字段验证、自身管理员保护、重置/停用/角色变化撤销旧令牌、删除及历史隔离、首段在上游完成前到达、完成后才持久化、重放去重、截断、取消、图片流请求，以及流中密码重置。上游使用本地 HTTP SSE 测试桩，真实跨 HTTP 增量传输已测，但不代表真实 Agnes 服务兼容性已测。

浏览器测试覆盖实际 UI 创建/编辑/重置/停用/启用/删除、普通模拟聊天、窄屏输入区、手机账号入口；另一项用浏览器流测试桩验证首段提前显示、取消后的未完成状态和输入保留。最新构建上的这两项均无未处理页面异常。测试自己创建的用户会清理，预览失败尝试留下的一个自有测试用户也已核实并清理。

构建仍提示 Browserslist 数据过期，这是现有依赖提示；本轮没有升级依赖。

## 实际文件清单

以下路径均相对 `vue3/`，只列本轮账号/聊天/界面工作。之前未提交的 my.rviz、导航侧栏修复仍保留，导航回归截图有更新，详情见 `docs/navigation-my-rviz.md`。

新增：

```text
backend/prisma/migrations/20261230000000_user_auth_version/migration.sql
backend/scripts/workbench.test.mjs
backend/src/controllers/chatStreamController.js
shared/sse.mjs
src/components/WorkbenchShell.vue
src/components/MessageContent.vue
scripts/workbench.browser.spec.mjs
scripts/workbench.playwright.config.mjs
docs/releases/V-3.0.1/report.md
docs/releases/V-3.0.1/login.png
docs/releases/V-3.0.1/overview.png
docs/releases/V-3.0.1/accounts.png
docs/releases/V-3.0.1/chat-empty.png
docs/releases/V-3.0.1/chat.png
docs/releases/V-3.0.1/chat-mobile.png
```

修改：

```text
package.json
backend/package.json
backend/prisma/schema.prisma
backend/scripts/navigation-local.mjs
backend/src/integrations/agnes/client.js
backend/src/middleware/authRequired.js
backend/src/routes/chat.js
backend/src/services/adminService.js
backend/src/services/authService.js
backend/src/services/chatService.js
backend/src/utils/jwt.js
scripts/start-navigation.mjs
src/api/chat.js
src/pages.json
src/pages/index/index.vue
src/pages/auth/login.vue
src/pages/chat/index.vue
src/pages/admin/index.vue
src/pages/profile/index.vue
src/stores/admin.js
src/stores/auth.js
src/stores/chat.js
docs/navigation-m1.md
```

## 联调边界与给 A 的接口需求

1. 确认真实环境的 H5/API 入口、现有登录与设备授权方式；本地演示数据与真实设备状态不可混合。导航目前仍是 M1 模拟读取，不具备网页实车导航控制能力。
2. 若香橙派助手需要逐段显示，需提供含 requestId、事件顺序、正文增量、最终结果及错误的流事件；同时明确取消等待与取消实际任务的区别。当前完整结果协议继续可用。
3. 导航后续仍需设备授权、地图/scan/TF/里程计/路径的实际话题、坐标系和时间戳约定；沿用已有导航报告的接口清单。本轮没有增加运动授权。
4. 真实模型 SSE、香橙派在线链路、真实图像/语音/设备操作、跨域及生产反向代理缓冲、APP/小程序均未验证。发布需另行安排 HTTPS、SSE 转发与数据库迁移；本轮没有执行发布。

截图：[登录](login.png)、[概况](overview.png)、[账号管理](accounts.png)、[空对话](chat-empty.png)、[聊天](chat.png)、[手机聊天](chat-mobile.png)。
