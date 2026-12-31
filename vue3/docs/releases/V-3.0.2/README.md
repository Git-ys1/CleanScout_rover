# V-3.0.2 本地 Agent 与实车导航只读联调

整合此前尚未发布的 Vizanti 导航工作台、本地文字 Agent 和会话管理。配套 C-6.0.6。是源码发布，不自动部署云服务、刷写设备或开通网页驾驶。

- vue3：本地工作台、账号管理、流式对话、会话归档与删除、分层记忆；OrangePi/agent：文字 Agent 与共享会话 CLI。启动入口在 vue3 下 npm run dev:agent、npm run chat:cli。
- 只读导航：Edge v1 接入地图、激光、TF、定位、粒子、状态和 A/B。V 线现场报告记录了停车状态真实浏览器绘制；尚未验证运动中路径和长时延迟。地图箭头用于显示，不能下发目标。
- 修复 Windows 新建本地工作台 SQLite 文件时的首次迁移失败。接板脚本要求先核验 SSH 主机并保存到用户 known_hosts；不再自动信任未知主机。运行库、聊天记录、实车截图和密钥不随版本发布。
- 发布复核：后端 34 项、聊天状态 5 项、Agent 12 项通过；导航模式前端构建通过。常驻 Edge 和管理员控制为后续任务，不属于本版已交付能力。

[Agent 记录](https://github.com/Git-ys1/CleanScout_rover/blob/V-3.0.2/vue3/docs/releases/V-3.0.2/agent-memory-report.md) · [实车联调记录](https://github.com/Git-ys1/CleanScout_rover/blob/V-3.0.2/vue3/docs/releases/V-3.0.2/navigation-live-report.md)
