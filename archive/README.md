# 历史与本机资料

[Raspberrypi](Raspberrypi/README.md) 保存树莓派旧资料。现用 [ROS 工作区](../OrangePi/catkin_ws/) 在 OrangePi 下。

当前开发入口见[项目首页](../README.md)。这些工程用于追溯、比对或回滚，旧脚本中有历史机型、路径与串口配置，不能直接作为现车操作指令。

| 目录 | 内容 |
| --- | --- |
| Arduino | 原始 Tyler、受控库、UNO 草图和编译工具，两个 Tyler 示例有独立修改 |
| OpenMV | 早期相机与机械臂原型 |
| STM32 | 独立底盘、官方机械臂、自研机械臂、F411 和旧 overlay |
| Legacy | 旧 Keil 工作副本、F411 产物、与 vue3/tools 不同的 PC Worker |
| local | 只留本地的环境、下载、资料、旧实测、交接审阅，Git 忽略整个目录 |

本机资料在 `local/资料`，包括商家源码、总线手册、原任务书和 OpenMV 教程。原始镜像在 `local/下载`，转换环境及 Model Zoo 在 `local/旧环境`。机械臂压缩包和实测截图在 `local/旧实测`。使用 [迁移表](../docs/06_版本记录/C-6.0.0_工作区迁移.md) 查旧路径。开源和第三方来源见 [THIRD_PARTY_NOTICES](../THIRD_PARTY_NOTICES.md)。

本机接收新来件可放入 `local/来件/<交付日期或唯一标识>/`。每次保留原件和清单，先与指定提交及本地未提交内容比对，确认后按模块选择移植。不要把本地依赖、环境变量、模型、数据库或带身份信息的运行日志一起提交。
