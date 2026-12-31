# V3.0.1 本地文字 Agent 实施报告

日期：2026-12-31。按主人最新要求完成本地 CLI、前后端共享对话与后续 C 线交接；供主人验收。未提交 Git、未发布、未做本轮板端同步。

## 实际效果

- 使用真实 `deepseek-flash` API，终端显示多个增量片段后收到 done，退出码 0。
- 真实 `chat_local.py` 登录本地后端，终端发送联调代号 LOCAL-301；Vue 网页显示来源为“终端”的原消息。
- 在网页追问代号，模型回答 LOCAL-301，证明网页复用了终端上下文；该网页消息和模型回复同时出现在仍在线的 CLI。
- 真实工具调用 `get_capabilities` 返回 ok=true，模型明确说明底盘未接入，最终 done。未调用任何硬件接口。
- Edge 浏览器无页面异常；1366×900 和 390×844 尺寸输入区可见、无横向溢出。
- 新 UI 默认只呈现文字对话，设备图片/语音组件不在新入口中挂载；旧页面保存为 LegacyChat.vue。

截图：[桌面](agent-local-desktop.png)、[手机尺寸](agent-local-mobile.png)。
启动和配置：[Agent README](../../../../OrangePi/agent/README.md)。
协议与 C 线交接：[架构与本地协议](../../V-3.0.1_Agent架构与本地协议.md)。

## 本轮实际文件

新增 `OrangePi/agent/`：

- `.gitignore`、`README.md`、`run.cmd`、`run.sh`、`chat_local.py`
- `cleanscout_agent/__init__.py`、`__main__.py`、`config.py`、`provider.py`、`runtime.py`、`workspace.py`、`worker.py`
- `prompts/system.md`、`capabilities/catalog.json`
- `workspace/project.md`、`workspace/commands.md`、`workspace/migration.md`
- `tests/test_agent.py`
- 本地运行配置 `.runtime/api-key`（不纳入 Git，受 Windows ACL 保护；报告不包含其内容）。

新增 `vue3/`：

- `backend/src/agentLocal/hub.js`、`routes.js`
- `backend/scripts/agent-local.test.mjs`、`agent-local-http.test.mjs`
- `shared/agent-protocol.mjs`、`src/api/agentLocal.js`、`src/components/LocalAgentChat.vue`
- `src/pages/chat/LegacyChat.vue`（保留原有页面）
- `scripts/agent-live-smoke.mjs`
- `docs/V-3.0.1_Agent架构与本地协议.md`
- `docs/releases/V-3.0.1/agent-report.md`、`agent-local-desktop.png`、`agent-local-mobile.png`

修改 `vue3/`：

- `package.json`：增加 dev:agent、chat:cli 命令。
- `scripts/start-navigation.mjs`：增加 --agent 模式及前后端开关。
- `backend/src/app.js`：挂载本地 Agent 路由。
- `backend/scripts/navigation-local.mjs`：退出时关闭 Agent 子进程。
- `src/pages/chat/index.vue`：按本地配置选择新入口或原页面。

运行期间已有本地工作台数据库用于账号登录，测试隔离数据与浏览器临时文件均放在 vue3 内的忽略目录，生产构建产物在 vue3/dist。没有改变 A 的暂存区或 C 线源文件。

## 验证命令、退出码与边界

| 命令 / 工作目录 | 结果 | 退出码 |
| --- | --- | --- |
| `python -B -m unittest discover -s tests -v` / OrangePi/agent | 10 项通过：SSE、截断、取消、工具分片与越界、历史、密钥不进 repr | 0 |
| `node --test scripts/agent-local.test.mjs scripts/agent-local-http.test.mjs` / vue3/backend | 5 项通过：共享流、去重、隔离、取消、死进程、鉴权、非法包、禁用开关 | 0 |
| `npm run test:workbench` / vue3/backend | 11 项既有账号与旧聊天回归通过 | 0 |
| `node node_modules/@dcloudio/vite-plugin-uni/bin/uni.js build --mode navigation` / vue3 | 设置 VITE_AGENT_LOCAL=true 及本地 API/WS 后，H5 构建完成 | 0 |
| `python -B -m cleanscout_agent --prompt <短文字联通测试> --json` | 真实 Flash 增量回复、done | 0 |
| `python -B -m cleanscout_agent --prompt <读取能力清单请求> --json` | 真实工具调用、ok=true、最终回答 | 0 |
| `python -B chat_local.py` / OrangePi/agent | 实际交互登录、流式对话、网页双向消息、清空与退出 | 0 |
| `node scripts/agent-live-smoke.mjs` / vue3 | 真实网页追问复用 CLI 上下文、桌面与手机尺寸检查 | 0 |
| `git diff --check -- <本轮文件范围>` | 无空白错误；现有 CRLF 转换提示不影响运行 | 0 |

浏览器脚本第一次因默认 Playwright 浏览器未安装退出 1；改用已安装 Edge。随后因 uni-app 输出 uni-button，角色选择器匹配不到登录按钮而退出 1；修正为实际组件选择器后完成验证。没有自动重试 API。
构建提示 Browserslist 数据较旧；本轮没有更新依赖。

## 尚未验证 / 刻意留待下一阶段

- 本轮新增模块在香橙派 Python 3.8 上的安装与运行；本机实测 Python 3.7.6。最后一次只读连接仅确认板端版本，此后按用户指示转为本地实施。
- Edge 远端传输、设备鉴权与断线续接；目前只允许本机，不能直接暴露公网。
- ROS、导航、底盘、机械臂、相机和语音；能力列表只做交接设计，没有执行器。
- 长时负载、多设备与持久聊天存储；当前内存会话，后端重启即清空。
- 当前中止生成通过终止该账号模型进程实现，会清空该账号模型上下文，界面明确提示；不是硬件停车操作。

系统密钥未进入源码、截图或报告；没有读取其他实例的登录资料。最终验收由主人决定。
