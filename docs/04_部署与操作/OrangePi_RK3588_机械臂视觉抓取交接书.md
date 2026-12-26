# OrangePi RK3588 / YOLO11 / 机械臂视觉抓取交接书

> 本页是合并前基线。重启后先看[C-6.0.0 合并记录](../06_版本记录/C-6.0.0_合并记录.md)及[原版指令](C-5.2.6_香橙派指令合集.md)。板端与仓库存在差异，不要整目录同步。

更新时间：2026-09-20
接手范围：香橙派 RK3588、RKNN YOLO11、D435 RGB-D、总线舵机 ASCII/PRAD、机械臂视觉追踪与动态闭环抓取。

## 0. 先读结论

本仓库的 OrangePi 代码和常用指令仍然存在，但香橙派上的实际工作区、虚拟环境、模型、串口设备和代码版本必须现场核对，不能把文档中的历史“已验证”当作当前板端状态。

用户在 2026-09-20 反馈：板端脚本目前出现报错；机械臂曾经能动，但 YOLO 没有启动，怀疑串口异常。此反馈尚未在本机复现，也没有在当前线程远程操作机械臂。接手后的第一目标不是直接抓瓶，而是把 YOLO 感知链和串口只读链分别恢复，并保存原始错误日志。

## 1. 工作区和代码边界

Windows 主仓库：

```text
F:\Project\CleanScout_rover
```

板端预期工作区：

```text
~/rk3588_ai
```

板端预期结构：

```text
~/rk3588_ai/
├── rknn_lite_env/                         # 板端 Python 环境，不提交
├── rknn_model_zoo/                        # 官方上游 clone，不提交
├── models/official_yolo11.rknn            # YOLO11 RKNN 模型
├── arm_tracking_demo/                     # C-5.0.9 二维视觉追踪稳定线
├── arm_grasp_pipeline/                    # C-5.2.6 D435 动态闭环抓取线
├── scripts/use_realsense_rsusb.sh         # D435 RSUSB 运行时环境
└── debug_logs/                            # 现场日志，不提交
```

当前仓库 OrangePi 最新相关提交是 `6d778c96`（C-5.2.6，2026-07-24）。当前本地 Git 工作区另外有用户自己的未提交文件：`.vscode/settings.json` 和 `archive/local/旧实测/arm_grasp_pipeline.zip`；接手时不要清理或覆盖它们。

仓库代码不会自动同步到香橙派。新 Codex 必须先在板端记录：

```bash
hostname -I
uname -a
cd ~/rk3588_ai
git rev-parse --short HEAD 2>/dev/null || echo 'board workspace is not a git checkout'
```

如果板端不是 Git checkout，不要直接假定脚本就是当前仓库版本；从 Windows 仓库或 GitHub 同步后再比较文件和提交号。

## 2. 两条代码线不要混用

### `arm_tracking_demo/`：先恢复这条线

这是已经做过 YOLO11 + USB/D435 画面 + 000/001/003 视觉伺服的二维追踪线。它适合首先排查“YOLO 是否启动、画面是否正常、串口是否能读写、单轴方向是否正确”。默认应先 dry-run；真实运动必须逐轴、小步、人工看守。

主要入口：

```bash
cd ~/rk3588_ai/arm_tracking_demo
~/rk3588_ai/rknn_lite_env/bin/python3 yolo_arm_track.py --help
```

### `arm_grasp_pipeline/`：目标抓取主线

这是 C-5.2.6 动态闭环抓取实现。它使用实时 PWM 计算 `T_base_wrist`，再通过 `T_wrist_camera` 得到动态相机位姿；禁止把旧 `T_base_camera_reference` 接回默认真实路径。它已经有软件状态机、门控和无硬件测试，但仓库记录没有把它写成“实机抓取成功”。

正式入口是：

```bash
cd ~/rk3588_ai/arm_grasp_pipeline
bash tools/run_bottle_stage.sh {observe|center|pregrasp|approach|close|lift|oneclick|full}
```

`bottle_demo.py`、`tools/bottle_grasp_demo.py` 和 `legacy_fixed_view` 只用于历史诊断/显式回滚，不得作为默认现场入口。

## 3. 冻结的硬件和几何事实

- 平台：Orange Pi 5 Max 8GB / RK3588，目标系统 Ubuntu 20.04。
- 推理：RKNN Runtime/Lite 2.3.2，YOLO11，官方模型文件 `official_yolo11.rknn`。
- 相机：D435，RGB-D 对齐到 RGB；正式运行前执行 `source ~/rk3588_ai/scripts/use_realsense_rsusb.sh`。
- 机械臂协议：ASCII 总线舵机命令和 `PRAD` 回读，例如 `#000P1500T1000!`、`#000PRAD!`；不要套用 ROS2 参考工程的 `0x80/0x90` 二进制帧。
- 默认串口历史值：`/dev/ttyUSB0`、115200 baud；必须由 `ls -l /dev/ttyUSB* /dev/ttyACM*` 和 `scan_serial.py` 现场确认。
- 相机固定在 Servo004 定子，随 Servo000～003 运动，不随 Servo004 转子/Servo005 开合运动；Servo004 必须保持 PWM `1500`。
- 已冻结的 000～003 PWM 零位、方向和线性系数不得擅自修改。
- L3 总长 `190 mm`，拆成 Servo003 到 Servo004 定子 wrist `55 mm` + wrist 到闭合 TCP `135 mm`。
- 闭合 TCP 是爪子闭合时两指夹持中心；RGB 原点到闭合 TCP 的物理竖直差是 TCP 向下 `13 mm`，这不是 RealSense optical Z，也不是把 wrist→TCP 的 Z 直接写成 `-13 mm`。
- 机械臂安装基座高出桌面 `120 mm`。
- D435 在约 `0.17 m` 内深度不可靠；程序必须停止继续使用异常近距深度。最终接近只能在满足状态机门禁后做水平工具前向小步。
- 关闭程序或失败时保持最后姿态；不得自动发送 `PDST`。只有操作员明确要求停止时才使用单轴/明确 ID 的停止命令。

## 4. 接手后的第一轮现场顺序

所有真实运动前，先确认急停/断电手段可触达；一次只允许运行一个占用相机或串口的程序。

### A. 板端环境和进程

```bash
cd ~/rk3588_ai
source ~/rk3588_ai/scripts/use_realsense_rsusb.sh
PY=~/rk3588_ai/rknn_lite_env/bin/python3
$PY --version
$PY -c 'import cv2, numpy; print("opencv/numpy ok")'
$PY -c 'import rknnlite; print("rknnlite ok")'
$PY -c 'import serial; print("pyserial ok")'
ls -l /dev/video* /dev/ttyUSB* /dev/ttyACM* 2>/dev/null || true
fuser -v /dev/video0 /dev/ttyUSB0 2>/dev/null || true
pgrep -af 'yolo11|yolo_arm_track|d435_yolo_grasp|bottle_grasp|arm_servo_tune' || true
```

如果没有 `serial`，只在板端虚拟环境安装：

```bash
$PY -m pip install pyserial
```

如果 `/dev/video0` 或 `/dev/ttyUSB0` 被旧进程占用，先记录 PID 和命令行，再由现场操作者确认后结束旧进程；不要盲目杀掉所有 Python 进程。

### B. 先让 YOLO 独立启动，不碰机械臂

```bash
cd ~/rk3588_ai/rknn_model_zoo/examples/yolo11/python
source ~/rk3588_ai/scripts/use_realsense_rsusb.sh
$PY yolo11_camera.py \
  --model_path ~/rk3588_ai/models/official_yolo11.rknn \
  --target rk3588 --camera 0 --width 640 --height 480 --fps 30 \
  --fourcc MJPG --no_show --max_frames 30 \
  --snapshot_path ~/rk3588_ai/debug_logs/yolo11_smoke.jpg
```

若此步失败，先不要启动任何机械臂脚本。优先检查：模型路径、`rknnlite` 导入、`librknnrt.so`、`/dev/video0` 是否是真实 Video Capture 节点、摄像头是否被旧进程占用。

### C. 再做串口只读和协议确认

```bash
cd ~/rk3588_ai/arm_tracking_demo
$PY tools/scan_serial.py
$PY tools/bus_servo_probe.py --serial_port /dev/ttyUSB0 --baudrate 115200 --read position --ids 0-5
$PY tools/bus_servo_probe.py --serial_port /dev/ttyUSB0 --baudrate 115200 --command '#000PRAD!'
```

重点保存输出中的 `port`、`baudrate`、`rx_len`、回复原文和异常。`rx_len=0` 时按端口/线序/电源/收发方向/DTR-RTS/总线接入位置排查；不要先改 PWM 或换协议。

### D. 恢复二维追踪，再进入 RGB-D

先 dry-run：

```bash
cd ~/rk3588_ai/arm_tracking_demo
$PY yolo_arm_track.py \
  --model_path ~/rk3588_ai/models/official_yolo11.rknn \
  --target rk3588 --camera 0 --track_class any \
  --dry_run true --enable_arm --print_cmd --no_show --max_frames 30
```

确认 YOLO 检测输出稳定、串口只读正常后，才允许现场操作者单轴真实小步验证；不要一开始运行一键抓取。

RGB-D 只读入口：

```bash
cd ~/rk3588_ai/arm_grasp_pipeline
source ~/rk3588_ai/scripts/use_realsense_rsusb.sh
$PY tools/realsense_env_check.py
$PY tools/configure_hand_eye_tcp.py --check-only
$PY tools/grasp_offset_tuner.py --check-only
RUN=~/rk3588_ai/debug_logs/observe-$(date +%Y%m%d-%H%M%S)
mkdir -p "$RUN"
$PY tools/d435_yolo_grasp.py --mode observe --target_class bottle \
  --dry_run false --serial_port /dev/ttyUSB0 --max_frames 30 \
  --save_dir "$RUN" --metrics_path "$RUN/events.jsonl" --no_show \
  2>&1 | tee "$RUN/console.log"
```

## 5. 当前正式抓取阶段命令

命令仍在 `OrangePi/rk3588_ai/指令合集.md` 和 `arm_grasp_pipeline/README.md`。现场以脚本实际 `usage` 和当前配置为准：

```bash
cd ~/rk3588_ai/arm_grasp_pipeline
bash tools/run_bottle_stage.sh observe
bash tools/run_bottle_stage.sh center
bash tools/run_bottle_stage.sh pregrasp
bash tools/run_bottle_stage.sh approach
bash tools/run_bottle_stage.sh close
bash tools/run_bottle_stage.sh lift
```

快捷命令：

```bash
bash tools/run_bottle_stage.sh oneclick   # center -> approach，停在 FINAL_ALIGN，不闭爪
bash tools/run_bottle_stage.sh full       # 仅在闭爪标定和前置阶段验收完成后
```

重要：当前配置 `gripper_close_calibrated=false`，直接请求 CLOSE/VERIFY/LIFT 会被标定门禁拒绝。但 `full` 先执行真实 `center`，再单独请求 `lift`，因此在拒绝前机械臂就可能移动。`oneclick` 也会真实运动。排查时选只读 `observe`。Servo005 的候选 PWM 不是闭爪成功证据。

## 6. 串口问题排查表

| 现象 | 先查 | 不要先做 |
| --- | --- | --- |
| YOLO 没启动 | `rknnlite`、模型路径、`/dev/video0`、占用进程 | 先启动机械臂或改 IK |
| `No module named serial` | 当前 `$PY` 是否为 `rknn_lite_env/bin/python3`，再安装 pyserial | 用系统 Python 代替板端环境 |
| `Permission denied /dev/ttyUSB0` | `id`、`groups`、设备权限、是否已有进程占用 | 修改程序协议 |
| `rx_len=0` / PRAD 无回复 | 设备节点、USB 线、总线供电、TX/RX/收发器方向、DTR/RTS、波特率 | 当作“舵机到位”或盲发动作 |
| 只有部分 ID 回读 | 记录每个 ID；当前历史上 003～005 可能无回读但仍有动作表现 | 为了绕过门禁把缺失 ID 伪造成成功 |
| 摄像头打不开 | `v4l2-ctl --list-devices`、`fuser /dev/video*`、RSUSB 环境 | 混用不同 pyrealsense2/librealsense 版本 |
| 画面窗口不出现 | 用 `--no_show` 保存结果，或在 NoMachine 设置 `DISPLAY=:0` | 认为 YOLO 没运行 |
| 机械臂会动但程序停了 | 先看 `events.jsonl` 的 `command_written`、`readback_reached`、`stop_reason` | 把串口写完当作到位 |

## 7. 不可破坏的安全边界

1. 不修改已冻结的 Servo000～003 PWM 零位、方向、线性系数。
2. 不把 Servo004 从 `1500` 改成追踪轴；相机安装在其定子上。
3. 不把 Servo005 缺失 PRAD 当成“可以跳过”的真实运动许可。
4. 不恢复固定 `T_base_camera_reference` 到默认真实抓取路径。
5. PREGRASP 到达后必须重新识别、测深度、读 PWM、重算坐标。
6. APPROACH 每步仅 5～10 mm，每步后重新观测；目标丢失/切换、深度异常、IK 失败、PWM 回读失败必须停。
7. 串口发送完成、动作执行时间结束、Servo005 到达某个 PWM 都不等于抓取成功。
8. 不自动发送 `PDST`；保持最后姿态，停止由现场操作者决定。
9. 所有日志保存到 `~/rk3588_ai/debug_logs/<run>/`，不要把日志、视频、模型、虚拟环境提交进 Git。

## 8. 接手完成标准

新 Codex 第一次工作结束时，应回传一份现场报告，至少包含：

```text
board hostname / IP / OS / Python path
repository commit or file-sync evidence
RKNN Runtime / rknn-toolkit-lite2 versions
model path and sha256
camera nodes and 30-frame YOLO smoke result
serial port / baud / pyserial version
PRAD replies for IDs 0..5, with missing IDs explicitly listed
arm_tracking_demo dry-run result
arm_grasp_pipeline observe result
exact first failure, full traceback, and log directory
```

在这份报告完成前，不要宣称“抓取链路已恢复”。恢复顺序必须是：YOLO 独立启动 → 串口只读 → 二维视觉追踪 → D435 observe → center/pregrasp → approach → 单独闭爪标定 → close/lift。

## 9. 关联文件

- `OrangePi/rk3588_ai/README.md`：RKNN/YOLO 基线和历史诊断。
- `OrangePi/rk3588_ai/指令合集.md`：常用命令全集；其中部分开头文字为历史答辩说明，当前以 `run_bottle_stage.sh` 和本交接书为准。
- `OrangePi/rk3588_ai/arm_tracking_demo/`：二维视觉追踪。
- `OrangePi/rk3588_ai/arm_grasp_pipeline/README.md`：动态闭环抓取说明。
- `OrangePi/rk3588_ai/arm_grasp_pipeline/CHANGELOG_DYNAMIC_GRASP.md`：C-5.2.6 逐文件变更。
- `OrangePi/rk3588_ai/arm_grasp_pipeline/config/arm_grasp_default.json`：冻结配置和门禁。
- `docs/05_测试与验收/VERIFY/C-5.2.0_arm_camera_tcp_measurement_sheet.md`：测量依据。
- [树莓派端交接书](树莓派端_退休交接书.md) 仅适用于 Raspberrypi/ROS 端。
