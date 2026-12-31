# OrangePi

Orange Pi 5 Max 8GB / RK3588 / Ubuntu 20.04.6 是当前单板主机。ROS Noetic 维护入口：[catkin_ws](catkin_ws/README.md) · [日常指令](指令合集.txt) · [导航记录](docs/README.md)。部署时将 catkin_ws 的内容同步到板端 ~/cleanscout_rover，保留 ~/.ros/cleanscout 下的点位。旧树莓派资料在 [archive/Raspberrypi](../archive/Raspberrypi/README.md)。下方为边缘 AI 与机械臂历史基线。

## C-6.0.0 开发入口

机械臂和 Agent 已合入本地，未向实机同步。先读[合并记录及 C-6.0.X Noetic 迁移顺序](../docs/06_版本记录/C-6.0.0_合并记录.md)。板端 Agent 源码在 [vue3/tools/orangepi-yolo-agent](../vue3/tools/orangepi-yolo-agent/)，Windows 只读观察工具在 [tools/usb-arm-observer](tools/usb-arm-observer/)。迁移的是树莓派 ROS Noetic 工作区，不引入 ROS2。

## 历史验证状态

| 项目 | 状态 |
| --- | --- |
| RKNN Runtime | 已修复 `/usr/lib/librknnrt.so` 损坏问题，Runtime 2.3.2 可用 |
| RKNPU Driver | `0.9.6 20240322`，C API 与 Python RKNNLite 均验证通过 |
| YOLO11 图片检测 | 官方 `official_yolo11.rknn` 可完成 NPU 推理、后处理和结果图保存 |
| YOLO11 摄像头检测 | USB 摄像头、OpenCV 窗口、NPU 推理、截图和视频保存均已跑通 |
| 机械臂视觉追踪 | C-5.0.9 进入 `bottle` 三轴组合调参阶段；启动先回标准位姿，已用响应测试把三轴抖动分数从 347.8 降到 188.4 |
| ROS / 机械臂融合 | 暂不接 ROS；当前只做 OrangePi 直连下位机的安全原型 |

## 目录

| 路径 | 说明 |
| --- | --- |
| [rk3588_ai/](rk3588_ai/) | OrangePi RK3588 AI 基线、任务书、报告、脚本和 overlay |
| [rk3588_ai/指令合集.md](rk3588_ai/指令合集.md) | 交付包历史命令，含真实动作。原版指令见[这里](../docs/04_部署与操作/C-5.2.6_香橙派指令合集.md) |
| [rk3588_ai/arm_tracking_demo/](rk3588_ai/arm_tracking_demo/) | YOLO11 目标框到 000 yaw / 001 lift / 003 pitch 的机械臂视觉追踪 demo |
| [rk3588_ai/arm_grasp_pipeline/](rk3588_ai/arm_grasp_pipeline/) | C-5.1.1 RGB-D 深度抓取预研管线：D430/D435 smoke、像素反投影、IK、mock 抓取状态机 |
| [rk3588_ai/model_zoo_overlay/](rk3588_ai/model_zoo_overlay/) | 对官方 RKNN Model Zoo v2.3.2 的轻量覆盖文件 |
| [rk3588_ai/UPSTREAMS.md](rk3588_ai/UPSTREAMS.md) | 被忽略的上游仓库、虚拟环境、模型和日志的恢复说明 |

## 不入库内容

以下内容属于板端/本地运行环境，不提交到主仓：

- `rknn_toolkit2_env/`
- `rknn_lite_env/`
- `rknn_model_zoo/` 上游完整仓库
- `models/`
- `debug_logs/`
- `.rknn` / `.onnx` / `.pt` 模型文件
- 验收视频

需要完整上游代码时，在板端或开发机重新 clone 官方 `airockchip/rknn_model_zoo`，再把 `model_zoo_overlay/` 覆盖进去。当前对应上游为：

```text
https://github.com/airockchip/rknn_model_zoo.git
tag v2.3.2
commit bad6c73
```

也可以直接使用：

```bash
cd OrangePi/rk3588_ai
bash scripts/apply_model_zoo_overlay.sh ~/rk3588_ai
```
