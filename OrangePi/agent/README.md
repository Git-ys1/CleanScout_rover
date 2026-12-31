# CleanScout 文字 Agent · V3.0.2

Python 标准库实现，兼容本机 Python 3.7 和香橙派 Python 3.8。无需安装模型、语音组件或 Agent 框架。
使用官方 `deepseek-flash`，关闭思考模式，真正按 SSE 片段显示回复。不回退 Pro 或旧 Agnes。

## 本机：终端和网页共享会话

在 `F:\Project\CleanScout_rover\vue3` 打开两个终端：

```powershell
# 终端一：启动本地后端和网页
npm run dev:agent

# 终端二：连接同一会话
npm run chat:cli
```

网页访问 http://127.0.0.1:5178 ，登录后打开“智能助手”。CLI 输入同一工作台账号的密码，默认用户名 admin。
同一账号共享当前会话和实时消息；不同账号相互隔离。CLI `/new` 新建并保留旧记录、`/sessions` 列表、`/use ID` 切换、`/archived` 归档列表、`/archive ID` 归档、`/delete ID` 删除、`/memory` 查看记忆、`/cancel` 停止、`/exit` 退出；等待生成时 Ctrl+C 停止本轮。
CLI 退出不会关闭网页会话。关闭网页也不会自动取消后端生成；需要点击“停止生成”。
连通失败时明确报错，不自动重连、重发或切换模型。

共享模式将会话和记忆保存到 `vue3/.runtime.local/workbench/agent.sqlite`，重启服务后仍保留。当前 Node 环境为 24.11，使用内置 `node:sqlite`；Python 引擎仍兼容 3.7/3.8。尚未验证板端 Node 环境。
网页提供会话改名、归档/恢复、删除和记忆编辑。以“记住……”或“记下……”开头的明确请求会尝试保存为核心记忆，保存结果以界面通知和记忆面板为准。
最近完整对话、早期摘录、核心偏好和可检索资料分层使用；不把所有历史每次送给模型。资料和旧聊天目前按关键词检索，不是向量检索。
删除会话同时删除从该会话产生的记忆；手动添加的独立记忆保留。单独删除记忆不会擦除聊天原文，原文仍可能被历史检索找到。

首次配置 DeepSeek 密钥：在本目录运行 `python -B -m cleanscout_agent --configure`，隐藏输入。
配置存在 `.runtime/api-key`，已被本目录 `.gitignore` 排除。Linux 创建时权限 600；本机已单独限制 Windows ACL。
不要把密钥放进前端环境变量、文档、命令行参数或 Git。

## 独立终端（不连接网页）

```powershell
# Windows，在本目录
.\run.cmd
```

```sh
# 香橙派：将本目录源码同步到独立目录后
sh run.sh --configure
sh run.sh
```

独立模式共用相同引擎，但会话只在当前进程里，**不会同步到网页**。
当前要满足双端同步，请使用 `chat_local.py` / `npm run chat:cli`。
本轮已按用户最新指示停止板端部署；香橙派离线时不影响本地开发。

## 文件职责

| 路径 | 职责 |
| --- | --- |
| cleanscout_agent/provider.py | DeepSeek HTTP/SSE，无自动重试，屏蔽推理字段 |
| cleanscout_agent/runtime.py | 受限工具循环、会话上下文、流式事件 |
| cleanscout_agent/worker.py | 后端与引擎之间的私有 JSONL 管道 |
| cleanscout_agent/memory.py | 恢复账号上下文，声明只读记忆/历史检索工具 |
| cleanscout_agent/workspace.py | 仅开放固定文档 ID 的三个只读工具 |
| chat_local.py | 登录 Vue 后端并同步会话的 CLI |
| prompts/system.md | 系统提示词、身份与能力边界 |
| capabilities/catalog.json | 当前真实可用能力清单 |
| workspace/*.md | 项目事实、指令表、旧模块整理 |
| tests/test_agent.py | 流式异常、工具边界、上下文、取消等测试 |

基础工具为 `get_capabilities`、`list_workspace`、`read_workspace`；共享模式增加 `memory_search`、`conversation_search`。没有 shell、任意文件读取、运动或传感器工具。
普通聊天最多 1024 输出 token；单条输入 8000 字符。共享模式恢复最多 10 轮完整对话、总量不超过 20000 字符；早期摘录最多 5000 字，核心记忆最多 50 条/6000 字。完整原文仍保存在数据库，分页读取。
每次模型请求读超时 25 秒、流处理检查 90 秒上限；本地后端另有整轮 120 秒硬终止。
工具最多三轮，每轮最多四个只读调用。失败和部分回复不进入模型历史。

详细协议与后续 C 线接口见 [V3.0.1 架构与协议](../../vue3/docs/V-3.0.1_Agent架构与本地协议.md)。
新增存储、分层记忆与未来同步见 [V3.0.2 设计](../../vue3/docs/V-3.0.2_Agent分层记忆与同步设计.md)。
官方模型与请求格式：[DeepSeek Chat Completions](https://api-docs.deepseek.com/api/create-chat-completion/)。
