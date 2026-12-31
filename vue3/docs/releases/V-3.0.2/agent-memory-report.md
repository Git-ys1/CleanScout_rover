# V-3.0.2 本地会话与记忆交付记录

日期：2026-12-31；实施：codexB；交主人评审。没有提交、推送、发布或连接香橙派，没有修改 C 线硬件代码。保留工作区已有改动及 A 的暂存区。

## 实际效果

- 流式输出跟随底部；手动上翻后保持阅读位置，点击“回到最新”恢复。桌面和 390×844 窄屏已验证，修复缩小窗口时历史侧栏遮挡正文。
- SQLite 按账号保存多会话、消息及记忆。会话可新建、改名、归档/恢复、删除；新建不清除历史；历史分页加载。
- 核心偏好每轮加入上下文，资料记忆/完整聊天按需关键词检索；共享 CLI 与网页使用同一账号数据库。服务恢复排除未完成回复，失败启动不会永远显示生成中。
- 使用临时测试账号和真实 DeepSeek：第一会话保存 `MEM-302`，第二会话准确复述；另存“月光柜位于东侧实验台”，模型通过资料检索回答位置。测试账号随后删除。
- 实际 `chat_local.py` 进程能读取保存的记忆与会话，`/new` 在 HTTP/网页侧创建新会话并保留旧会话。
- 用户删除清除关联 Agent 数据；本地 Agent 页面关闭但本地数据库仍已配置时也执行清理。接口测试确认其他账号的数据保留。

截图仅含测试数据：[会话和真实召回](sessions.png)、[桌面滚动](stream-follow.png)、[窄屏滚动](stream-follow-mobile.png)。

## 本轮实际文件清单与差异摘要

本轮从已完成的 V3.0.1 工作区继续。部分 V3.0.1 文件本来就未跟踪，因此 `git diff HEAD` 不能准确单独表示本轮增量。

| 文件 | 本轮内容 |
| --- | --- |
| `vue3/src/components/LocalAgentChat.vue` | 会话侧栏、记忆管理、分页、跟随/暂停滚动与窄屏收起 |
| `vue3/src/api/agentLocal.js` | GET/PATCH/DELETE 封装 |
| `vue3/shared/agent-protocol.mjs` | snapshot 会话与分页字段、记忆通知，移除界面 40 条截断 |
| `vue3/backend/src/agentLocal/store.js`（新增） | SQLite、账号隔离、预算、检索、来源级联、恢复 |
| `vue3/backend/src/agentLocal/hub.js` | 从数据库恢复上下文，持久请求去重，记忆桥接、流式落库 |
| `vue3/backend/src/agentLocal/routes.js` | 会话/记忆 CRUD 和分页接口 |
| `vue3/backend/src/services/adminService.js` | 删除账号时清理已配置 Agent 存储；保留既有管理权限规则 |
| `vue3/backend/scripts/navigation-local.mjs` | 本地持久库/隔离测试库配置 `LOCAL_AGENT_DB` |
| `vue3/backend/scripts/migrate-agent-v301.mjs`（新增） | 显式一次性迁移工具，拒绝覆盖已有会话；实际检查无待迁移消息 |
| `vue3/backend/scripts/agent-memory.test.mjs`（新增） | 重开库、隔离、预算、分页、归档与级联删除 |
| `vue3/backend/scripts/agent-local.test.mjs` | 内存测试库、旧记录保留、启动失败终态 |
| `vue3/backend/scripts/agent-local-http.test.mjs` | 跨账号 HTTP 拒绝、归档只读和账号删除清理 |
| `vue3/scripts/agent-memory.browser.mjs`（新增） | 界面 CRUD、滚动、可选真实模型召回 |
| `vue3/scripts/agent-memory-cli-smoke.mjs`（新增） | 实际 CLI 进程读取持久数据并新建会话 |
| `OrangePi/agent/cleanscout_agent/memory.py`（新增） | 恢复工作上下文、两类只读记忆工具 |
| `OrangePi/agent/cleanscout_agent/runtime.py` | 有桥接时挂载检索工具和记忆上下文 |
| `OrangePi/agent/cleanscout_agent/worker.py` | 私有 JSONL 记忆请求/响应 |
| `OrangePi/agent/chat_local.py` | 会话 ID、列表/切换/归档/删除/记忆命令与通知 |
| `OrangePi/agent/prompts/system.md` | 共享持久模式与独立临时模式能力说明 |
| `OrangePi/agent/tests/test_agent.py` | 恢复上下文与检索桥接测试 |
| `OrangePi/agent/README.md` | V3.0.2 使用、数据位置和限制 |
| `OrangePi/agent/capabilities/catalog.json` | 共享模式条件能力 |
| `OrangePi/agent/workspace/project.md`、`commands.md` | 当前事实和新命令 |
| `vue3/docs/V-3.0.2_Agent分层记忆与同步设计.md`（新增） | 当前架构、HTTP/SSE、双端增量同步设计、C 线需求 |
| 本目录报告及三个 PNG（新增） | 测试记录与截图 |

运行数据/构建产物：本地 `agent.sqlite` 及其 WAL/SHM、工作台测试账号创建删除、`.test-tmp` 中的隔离用例/浏览器临时目录、`dist/build/h5`。这些运行目录已由项目现有忽略规则排除，不作为源码提交。未读取或输出 API 密钥；沿用已配置的调用通道。

## 实际命令、退出码和结果

| 工作目录 | 命令 | 退出码/结果 |
| --- | --- | --- |
| `OrangePi/agent` | `python -B -m unittest discover -s tests -v` | 0；12 项通过 |
| `vue3/backend` | `node --test scripts/agent-memory.test.mjs scripts/agent-local.test.mjs scripts/agent-local-http.test.mjs scripts/workbench.test.mjs` | 0；22 项通过，含原有账号/流式聊天回归 |
| `vue3` | `node scripts/agent-memory.browser.mjs` | 修正定位器后 0；离线模型测试覆盖 UI CRUD、跟随/上翻/回底部 |
| `vue3` | `node scripts/agent-memory.browser.mjs --live` | 服务就绪后 0；真实模型跨会话与资料检索、刷新恢复、最终窄屏验证 |
| `vue3` | `node scripts/agent-memory-cli-smoke.mjs` | 0；实际 CLI 与后端共享持久数据，无模型调用 |
| `vue3` | `node node_modules/@dcloudio/vite-plugin-uni/bin/uni.js build --mode navigation` | 0；最终前端构建完成 |
| 项目根 | `git diff --check -- vue3 OrangePi/agent` | 0；有已有文件 CRLF/LF 提示，无空白错误；该命令不检查未跟踪文件 |
| `vue3` | `npm run dev:agent` | 长驻运行，最终启动保留供主人查看；无结束退出码 |

浏览器/CLI 脚本从 `WORKBENCH_ADMIN_PASSWORD` 环境变量取得现有工作台测试登录，文件不保存账号密码。构建设置 `VITE_AGENT_LOCAL=true`、`VITE_API_BASE_URL=/api`、`VITE_WS_BASE_URL=ws://127.0.0.1:3013`。

过程中发现并处理的失败：SQLite LIKE 的 ESCAPE 初版长度不符导致单测失败，改为 `!` 转义后通过；浏览器“新对话”定位同时匹配标题和按钮，限定到工具栏后通过；第一次真实浏览器启动早于 Vite 就绪，报连接拒绝且未发模型请求，确认端口监听后完成验证。没有自动重发模型请求。

非失败提示：Node 内置 SQLite 当前显示 experimental；Browserslist 数据较旧；未为消除这些提示升级依赖。

## 证据边界与后续

- 重启持久性由真实磁盘 SQLite 关闭重开测试覆盖；浏览器刷新恢复也已实测。不是断电损坏恢复、长期压力或磁盘耗尽测试。
- 长回复滚动由受控 SSE 连续片段验证；真实 DeepSeek 另测三轮短对话。测试成功不保证模型对任意自然语言都会准确提取记忆。
- 没有语义向量检索、自动事实归纳、完整长会话递归总结。当前早期内容为有限窗口摘录，更早原文通过关键词检索。
- 没有上板、云端发布、Edge 双端同步或离线模型。独立 CLI 仍为临时会话；共享模式持久化服务当前在本机。
- 本轮账号库和 Agent 库为两个 SQLite 文件，删除账号与清理 Agent 数据不是跨库原子事务；异常磁盘故障下仍需运维核对。未实施多进程共库或分布式写入。
- C 线需提供板端运行环境、设备身份、Edge 认证/确认语义；同步设计详见[架构文档](../../V-3.0.2_Agent分层记忆与同步设计.md)。

以上为实施与验证结果，最终验收由主人决定。
