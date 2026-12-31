# 队友实现整理

队友不是没有实现。旧代码以混合脚本目录交付，尚未形成这次要求的独立文字 Agent 模块。

| 旧模块 | 已有内容 | 本阶段处理 |
| --- | --- | --- |
| Agent/agent.py | Agnes API、终端输入、会话历史、失败不入历史 | 沿用这些交互约定；重构为 DeepSeek 流式引擎 |
| Agent/cloud_agent.py | 云端图像问答、温度/物品记忆分支 | 保留原处，列为后续感知适配器候选 |
| Agent/voice_local | llama-server + Qwen2.5 1.5B GGUF | 保留原处；新入口不加载 |
| Agent/voice_asr | Sherpa 流式中文识别 | 保留原处；新入口不加载 |
| Agent/voice_tts | Piper、Melo 等语音合成 | 保留原处；新入口不加载 |
| Agent/voice_actions.py、voice_arm_worker.py | 语音动作与机械臂桥接 | 不迁入执行路径，需 C 线审阅后独立接入 |
| rk3588_ai | RKNN/YOLO/相机与抓取实验 | 保留原处，未来统一成只读感知接口 |
| cleanscout_rover / rover | C 线 ROS 与点位导航 | 由 C 线维护，当前没有接入 |

没有迁移旧目录的密钥、聊天记录、图片、数据库、模型权重或日志，也没有改动旧服务。
新模块使用自己独立的密钥和提示词。能力清单是当前入口的状态，不表示旧机器上的软件被卸载。
