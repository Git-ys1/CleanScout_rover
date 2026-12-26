# 旧机械臂控制系统恢复记录

日期：2026-10-02。实际板端工程：`/home/orangepi/rk3588_ai`。

本轮没有发送运动、夹爪、PDST、标定或限位修改指令。实际串口写入仅为已确认的 `#000PRAD!`～`#005PRAD!` 位置查询。固定流程和闭爪/抬升均只在模拟串口中验证。

## 1. 现场保护与版本

- Windows 工作目录：`D:\Agent`；本地仓库：`D:\Agent\CleanScout_rover`。
- 本地起始 commit：`e15d90e2fdaeb58cf8b658a8d9a584e48c43f679`。
- 起始未提交修改为 `serial_servo_adapter.py`、`tests/test_serial_readback.py`、`yolo_arm_track.py`，全部保留。没有 checkout/reset/提交。
- 本地修改前备份：`D:\Agent\restore-backups\20261002-193230\local-rk3588_ai-before.tar.gz`，另存原有 diff。
- 板端根目录不是 Git 仓库。完整工程备份在工程之外：`/home/orangepi/restore_backups/rk3588_ai-20261002-193201.tar.gz`，约 983 MiB，包含依赖环境、模型、源码、配置、历史日志和旧备份。
- 完整备份已完成 tar 内容校验，并生成 `.sha256`、`.manifest`、`.complete`。先完成备份，后修改源码。
- 修改前源码另存 `arm-source-20261002.tar.gz`。部署前逐文件比对原始内容；只覆盖原始版本或本轮已知补丁版本，不覆盖其他修改。
- 修改清单/哈希及补丁：`/home/orangepi/restore_backups/deployed-files-20261002.json`、`restore-changes-20261002.diff`。

## 2. 实际系统环境

| 项目 | 检查结果 |
| --- | --- |
| 主机 | orangepi5max，aarch64 |
| 系统 | Orange Pi 1.0.0 Focal / Ubuntu 20.04.6 LTS |
| 内核 | 5.10.160-rockchip-rk3588 |
| 系统 Python | /usr/bin/python3，3.8.10 |
| 工作 Python | rk3588_ai/rknn_lite_env/bin/python3，3.8.10 |
| venv NumPy / OpenCV | 1.24.4 / 4.2.0 |
| pyserial / PyYAML | 3.5 / 5.3.1 |
| RKNN Lite / runtime / driver | 2.3.2 / 2.3.2 / 0.9.6 |
| RealSense | venv 内 2.55.1 包；启动脚本选择隔离的 RSUSB 2.56.5 原生模块 |
| ROS | 安装了 Noetic；本机械臂运行链不依赖 ROS 节点 |
| 网络 | wlan0，当前地址 10.78.139.224；旧地址 192.168.8.148 不再可达 |
| 串口权限 | orangepi 属于 dialout；/dev/ttyUSB0 存在 |
| 故障服务 | systemctl --failed 返回 0 个 |

已实际执行 uname、os-release、架构、Python/which、pip 版本、系统和 venv 的 pip freeze、USB、串口、进程、监听端口及服务检查。详细输出保存在 `environment-20261002.txt`，没有升级或安装依赖。

shell 登录环境会载入 ROS Noetic，ROS 地址仍为旧网段；机械臂源码的 `ros_compat.py` 是数据结构/打印桥，不调用 rospy/rclpy，所以这不是当前机械臂控制的阻塞点。

## 3. 项目结构与真实入口

```text
rk3588_ai/
  arm_tracking_demo/
    arm_driver.py                 文本/参考二进制协议封装
    visual_servo.py                视觉伺服
    target_selector.py
    yolo_arm_track.py              彩色跟踪入口
    config/arm_track_config.yaml   实际默认跟踪配置
    tools/arm_servo_tune.py        固定 PWM 手动工具
    tools/save_arm_start_pose.py   调用上述工具的保存入口
    tools/bus_servo_probe.py       PRAD 和原始协议探测
  arm_grasp_pipeline/
    config/arm_grasp_default.json  实际默认抓取配置
    serial_servo_adapter.py        串口及回读到位验证
    arm_motion.py                 运动封装
    official_kinematics.py         Python 移植的原有运动学
    grasp_planner.py               保留的固定流程和动态规划
    legacy_fixed_view_runtime.py   保留的固定视角执行链
    grasp_state_machine.py        动态状态机
    realsense_source.py            D435 彩色/深度对齐
    rknn_yolo_detector.py          复用模型仓库 YOLO11
    tools/run_bottle_stage.sh      现场手动启动包装
    tools/bottle_grasp_demo.py
    tools/d435_yolo_grasp.py
    tools/mock_grasp_cycle.py      固定流程模拟入口，已恢复
    tools/mock_dynamic_grasp_cycle.py
  scripts/use_realsense_rsusb.sh
  rknn_lite_env/
  rknn_model_zoo/examples/yolo11/python/
  models/official_yolo11.rknn
```

`find . -maxdepth 4 -type f | sort` 结果另存；源码/启动脚本清单在 `source-inventory-20261002.txt`。没有找到调用本工程的 systemd 单元或桌面自启动项，当前通过 SSH 手动执行。Desktop、Documents、catkin_ws/src 的相关入口搜索也没有发现另一条机械臂控制入口。

## 4. 确认的调用链

1. 手动固定控制：`arm_servo_tune.main → parse_assignments/read_positions → move_servos/pack_move → transact → pyserial`；保存工具 `save_arm_start_pose.py → arm_servo_tune.main`，原调用关系保留。
2. 跟踪：`yolo_arm_track.run → load_config → build_driver/VisualServo → ArmDriver.connect → 可选 prepare_tracking_pose → YOLO 检测/target_selector → visual_servo.update → set_axis_values/set_yaw_pitch → close`。连接本身不移动，但准备姿态和后续控制会移动。
3. 原固定流程模拟：`mock_grasp_cycle.main → run_legacy_fixed_view → 固定观测转换 → build_fixed_view_grasp_plan → OPEN/PRE_GRASP/APPROACH/CLOSE/LIFT → ArmMotion → SerialServoArmAdapter`。每阶段有模拟 PRAD 证据；保留旧流程模块，没有恢复已经删除的旧状态机类。
4. 动态流程：`d435_yolo_grasp.main → config/FrameTransforms/OfficialArmKinematics → RknnYolo11Detector/D435Source → DynamicGraspStateMachine → 新观测/状态查询/规划 → ArmMotion → serial adapter`。
5. 现场包装 `run_bottle_stage.sh` 调用 observe 或 bottle demo。center、pregrasp、approach、oneclick、full 均显式使用真实输出参数，不可在此次诊断中直接运行。

异常经错误码、Exception/traceback 或状态机停止原因记录；本轮未增加自动运动重试。跟踪/抓取已有的退出保持姿态逻辑保留，没有自动 PDST。

## 5. 通信方式与实际依赖

- CH340 USB 串口 `1a86:7523`，115200，稳定标识 `/dev/serial/by-id/usb-1a86_USB_Serial-if00-port0` 指向 ttyUSB0。
- 运动格式为 `#xxxPxxxxTxxxx!`，多轴用 `{...}`；位置查询为 `#xxxPRAD!`。
- Python 通信封装是工程自身的 ArmDriver/SerialServoArmAdapter；没有发现当前入口调用厂商 movej/movel RPC SDK。
- 运动学是现有 Python/NumPy 移植，并非重新更换 SDK。RKNN、RealSense 使用既有 aarch64 原生运行库。
- 夹爪通过 Servo005 PWM；Servo004 在抓取链中要求 1500。
- 当前入口未发现 CAN、Modbus、GPIO/PLC 控制、MoveIt、ROS topic/service/action 或机械臂 TCP/UDP 控制。系统安装某组件不等于工程使用它。
- 本轮没有烧写下位机固件，也没有验证硬件急停功能。PDST 不能当作已经验证的安全急停。

## 6. A～F 分类

| 类别 | 文件/功能 | 结论 |
| --- | --- | --- |
| A 可继续使用 | 串口封装、官方运动学、geometry/fixed_view/planner、目标追踪、视觉居中、RKNN、D435 | import/模拟测试通过，实际感知和只读查询可运行 |
| B 主体可用，问题待确认 | 历史 USB/串口掉线、机械臂当前观察姿态、真实到位及夹持 | 本轮没有复现 CH340 掉线；姿态/真实动作未验证 |
| C 接口/环境变化 | 旧 mock/安全检查、旧测试假设、RSUSB 格式解析 | 已按现有接口做局部修复，详见下表 |
| D 疑似未使用 | 历史 backup/deploy_staging、根目录重复配置、早期 kinematics_5dof | 默认入口未调用，全部保留 |
| E 重复实现 | 历史抓取备份、旧/新运动学参考、重复配置副本 | 不删除，不替换冻结的现有实现 |
| F 要确认后才能实测 | set/nudge、真实 tracking/bottle 阶段、原始 --command、PDST、标定保存工具 | 本轮只做代码审查/模拟，不执行真实动作或改点位 |

## 7. 已证明的故障与修复

| 证据/根因 | 修改 |
| --- | --- |
| 旧 mock 向新 GraspStateMachine 传 object_geometry/cfg，实际抛 TypeError | 接回现有 legacy_fixed_view_runtime / 纯固定规划器，复用 OPEN→LIFT 流程 |
| 旧测试张爪值硬编码 1000，但当前配置为 1112 | 测试读取既有配置；未更改硬件参数 |
| 原模拟目标位于伸展边缘，15 mm 验证抬升没有 IK | 仅内存模拟目标后退 30 mm；生产点位、限位、标定不变 |
| 水平径向补偿测试选了基座 Z 轴上的点，该方向无定义 | 更换非退化测试输入，保留生产拒绝检查 |
| 20° 测试要求小于 1e-9°，实际整数 PWM FK 为 20.1269° | 按三关节半 PWM 量化误差界验证，未修改运动学 |
| 旧打包测试漏掉现有 Servo004 固定保持规则 | 按既有规则检查 004=1500，005 不包含在不带夹爪的 IK 包内 |
| 手动工具接受其他舵机 ID 的回复，并用缓存/命令值代替失败 PRAD 做 nudge/save | 校验 ID/数值范围、每次查询清理旧回复；失败时拒绝相对运动和不完整保存 |
| 手动工具没有 dry-run；名为 dryrun 的 smoke 可传 false 发送真实动作/PDST | 增加模拟串口及保存预览；smoke 拒绝 false；通信边界支持 ROBOT_DRY_RUN=1 |
| 串口写入未检测短写，ArmDriver 没有 write_timeout | 增加有限写超时和短写错误，不重发运动 |
| D435 首次 15 fps 启动抛 BGR8→YUYV 格式解析错误 | 仅该明确格式报错触发原生 YUYV 重试，按 buffer dtype/stride 转成 BGR，保留深度对齐/内参/时序 |

RealSense 枚举仍宣称支持 BGR8，后续 BGR8 请求也成功；故这属于已观测到的格式协商/运行状态兼容故障，不能断言 BGR8 永久不支持或供电不足。原生 YUYV 分支已通过真实取流和像素转换检查，条件回退经过 mock 测试。

## 8. 板端修改文件和原因

1. `arm_tracking_demo/arm_driver.py`：环境 dry-run 覆盖、写超时、短写检查。
2. `arm_tracking_demo/tools/arm_servo_tune.py`：模拟模式、日志、ID 校验、不使用过期回读、不保存模拟配置、短写检查。
3. `arm_tracking_demo/tools/test_arm_driver_dryrun.py`：禁止在此 smoke 中开启真实输出。
4. `arm_tracking_demo/tools/test_restore_safety.py`：新增 10 项无硬件安全回归。
5. `arm_grasp_pipeline/serial_servo_adapter.py`：加入环境 dry-run；原有只读重连修复保留。
6. `arm_grasp_pipeline/realsense_source.py`：窄范围 YUYV 回退和 BGR 转换。
7. `arm_grasp_pipeline/tests/test_realsense_color_fallback.py`：新增 5 项格式回退/像素/错误边界测试。
8. `arm_grasp_pipeline/tests/dynamic_fakes.py`：模拟目标留出抬升余量。
9. `arm_grasp_pipeline/tests/test_closed_loop_state_machine.py`：张爪断言读取配置。
10. `arm_grasp_pipeline/tests/test_compensation_order.py`：修正退化输入。
11. `arm_grasp_pipeline/tools/mock_grasp_cycle.py`：复用保留的固定执行链恢复旧 mock 入口。
12. `arm_grasp_pipeline/tools/test_grasp_safety.py`：用保留的固定规划 API 验证安全，不调用已移除的构造接口。
13. `arm_grasp_pipeline/tools/test_official_kinematics.py`：量化误差界、004 保持规则。
14. `arm_grasp_pipeline/tools/test_fixed_view_grasp.py`：张爪断言读取配置。
15. `RESTORE_REPORT.md`：本记录。

本地镜像同步前比对确认 5 个业务/入口文件与板端修改前内容相同，已同步其补丁和 2 个新测试。板端旧测试修复没有覆盖本地较新的测试/入口实现；完整板端修复副本留在 `D:\Agent\orangepi-restore-20261002`。没有把本地整套较新抓取流程覆盖到板端。

## 9. 已验证内容及层级

| 层级 | 结果 |
| --- | --- |
| L1 启动 | Python 语法/脚本启动通过；旧固定 mock 不再 TypeError |
| L2 配置 | 既有 YAML/JSON 正常读取，部署前后内容与备份一致 |
| L3 import | pyserial/NumPy/OpenCV/RKNN/RealSense/机械臂模块成功 |
| L4 连接 | CH340 独占打开并完成只读连接；稳定设备名可用 |
| L5 状态 | Servo000～005 PRAD 全部回复；这是 PWM 查询，不等于全套故障码/真实编码器反馈 |
| L6 运动函数模拟 | 初始化打包、set/nudge、固定及动态运动模拟通过 |
| L7 夹爪模拟 | 张开/闭合只在内存模拟，保存预览不写配置 |
| L8 流程模拟 | 固定 OPEN→PRE_GRASP→APPROACH→CLOSE→LIFT 完成；动态模拟抓取验证及抬升完成 |

- 初始主测试：71 项，3 failure + 1 error。修复后主测试 76 项 + 新安全测试 10 项 + tools 测试 32 项，共 **118 项全部通过**。
- 临时副本和部署后的实际工程均通过 118 项；测试期间串口打开函数被禁止，真实分支只使用 fake serial。
- 旧固定 mock、动态 mock、运动学检查、安全检查、配置检查及多个只含 main 的检查入口分别执行通过；后者不计入 unittest 项数。
- D435 原生 YUYV 连续 30 帧；修复后的 RGB-D smoke 30 帧均有 ROI 深度，彩色 480×640×3、深度 480×640 对齐。
- D435＋YOLO 独立观察连续 30 帧，推理约 43～63 ms/帧，深度有效像素约 99.3%。
- D435＋YOLO＋实际 PRAD 共存：15 fps 和原配置 30 fps 各观察 12 帧，每组运行中 72 次查询全部成功，前后另读六轴。写入代理只允许 PRAD，运动写入为 0。
- 4、5 号本轮均正常回复；PWM 约为 `[1500,1501..1503,1500,1500,1500,1500]`，没有发送初始化姿态。
- 恢复时段内核日志出现一次 D435 SuperSpeed reset（19:38:07），未在上述共存测试中观察到 CH340 断开/EIO。不能据短测断言长期故障已根治。

## 10. 尚未验证/仍受阻的功能

- 当前相机未观察到稳定桌面抓取目标；偶尔 YOLO 标注远处 refrigerator，深度约 2.35 m，超出机械臂工作范围。感知链可运行，但不是一次有效的桌面目标动态定位验收。
- 未执行真实初始化、跟踪、接近、夹爪闭合、抬升、搬运或回位。
- 未实测急停、抓取力、机构负载、全路径避碰、真实 TCP 精度。
- 历史 USB/4、5 号回读异常、网络重置的长期根因尚未确认。本轮 SSH 会话曾被重置，重新连接后恢复，IP 无变化；不把这个现象归因于电源。
- 当前 hwmon 仅导出温度/风扇，power_supply 无输入电压/电流节点；本轮未取得 5 V 输入实测值。没有证据证明低电压，内部稳压器设定值也不能当作供电实测。
- 保留的固定视角链在相机随臂运动时使用固定参考矩阵，其真实运行仍有几何风险，不能把模拟成功当作现场可抓取证明。

## 11. 安全使用诊断模式

以下为板端安全的软件入口，使用既有 venv；模拟 PWM 不代表实际舵机位置：

```bash
cd ~/rk3588_ai
ROBOT_DRY_RUN=1 rknn_lite_env/bin/python3 arm_tracking_demo/tools/arm_servo_tune.py --read 0-5
ROBOT_DRY_RUN=1 rknn_lite_env/bin/python3 arm_grasp_pipeline/tools/mock_grasp_cycle.py
ROBOT_DRY_RUN=1 rknn_lite_env/bin/python3 arm_grasp_pipeline/tools/mock_dynamic_grasp_cycle.py
ROBOT_DRY_RUN=1 rknn_lite_env/bin/python3 arm_grasp_pipeline/tools/bottle_grasp_demo.py --check_config
```

`ROBOT_DRY_RUN=1` 对本轮修复的两种通信封装和手动工具强制模拟；它不是任意第三方脚本的通用沙箱。手动工具增加 `--dry-run`/`--dry_run`，模拟保存只打印，禁止串口打开和配置写入。旧原始协议工具仍需逐命令审查。

## 12. 下一步：需要人工确认的运动边界

最值得恢复的是既有桌面观察初始化姿态，再进行不运动的桌面 bottle 识别/深度/PRAD 观察。

拟使用既有 `demo_grasp.prepare_pose_pwms=[1500,1909,1968,620,1500,1112]`，既有时长 5000 ms。预计肩/肘/俯仰轴调整到原桌面视角，004 保持 1500，005 张开到 1112；不会闭爪或接近目标。本轮没有发送它。

真正执行前需要用户确认：夹爪无待保持物品，整段运动空间/桌面/线缆无碰撞风险，人员离开运动范围，能现场看守并操作已经可用的急停/断电手段。然后只做初始化和六轴回读，成功后再做静止观察；仍不自动进入完整抓取。

## 13. 日志与回退

所有本轮日志位于工程外 `/home/orangepi/restore_backups/`，包括环境、基线/临时/部署测试、PRAD、D435、RGB-D＋YOLO、15/30 fps 共存记录。恢复只涉及上述局部文件；对应原版在完整备份和源码备份内。不要在程序运行时整包覆盖工程。

## 14. 本轮完成范围

已完成当前可安全自动推进的软件恢复和验证。真实机械臂动作、实际桌面抓取和长期硬件稳定性尚未验证，后续须按上述运动边界取得现场确认。

## 15. 2026-10-02 居中运行中 D435 超时的追查

用户自行执行 `center --dry_run false --enable_arm --prepare_center_pose true`，日志位于 `debug_logs/center-20261002-202231/`。初始化和两轮居中命令完成，第三次取帧在 `pipeline.wait_for_frames()` 报 `Frame didn't arrive within 5000`。RKNN 加载及初始化成功，静态模型 dynamic-range 警告不是该次退出原因。

内核在 20:23:02 记录 D435 的 `usb 8-1` SuperSpeed USB 重置和 UVC probe `-32`，随后出现 usbfs 接口访问错误；20:30 的单独相机启动也报 `set_xu`、USB control transfer 和协议 `-71`，相机随后不能重新枚举。相机故障时机械臂 CH340 串口仍在。已确认的直接阻塞是 RGB-D 流失联及 USB 通信异常；导致 USB 异常的底层原因尚未确认，不能据此断言供电不足或相机与 YOLO/串口不能共存。内核日志中的多个 python PID 也不足以证明存在多个独立相机进程，原生工作线程可能使用不同任务 ID。

用户确认重新插拔相机后，D435 在 `usb 6-1` 以 5000M 重新枚举。相机静止状态下 10 次间隔取帧成功，含一次 5.8 秒等待、九次 2.9 秒等待。期间未打开机械臂串口。一次联合启动仍遇到 Z16 resolver 错误，一次原生 YUYV 启动首帧缺少彩色帧；后续直接原生取帧 20 对、对齐取帧 12 对成功。未根据偶发错误升级 SDK、修改校准或自动重试运动。

本次局部修改并已部署：

- `arm_grasp_pipeline/realsense_source.py`：取帧 SDK 错误包装为 `CameraStreamError`，保留异常链、分辨率和 fps，不用缓存图像代替，也不自动重新发送运动。
- `arm_grasp_pipeline/tools/d435_yolo_grasp.py`：在串口连接及姿态初始化前验证一对新鲜、对齐的 RGB-D 帧；运行错误记录阶段、异常及 traceback，并输出失败摘要和非零退出码；仍保持最后姿态，不自动发送 PDST。
- `arm_grasp_pipeline/tests/test_camera_stream_safety.py`：新增四项 mock 测试，覆盖取帧超时无重启、启动失败阻止初始化、首帧失败阻止串口连接、居中阶段丢帧不继续运动。

修改前备份：`/home/orangepi/restore_backups/center-timeout-before-20261002-203147.tar.gz`。部署前逐文件与该备份比对，未覆盖外部修改；SHA 记录 `center-timeout-deployed-20261002.json`。再次确认源码备份中八个配置文件字节未变。Windows 镜像同步采用同样局部补丁，保留其原有入口末尾异常处理，未整文件替换较新实现；本地备份位于 `D:\Agent\restore-backups\center-timeout-20261002-2040\`。

验证结果：

- 临时副本与实际部署均通过 pipeline 全部 80 项测试；测试期间全局阻断真实串口打开，测试中的 FakeSerial 分支照常执行。
- 真实 D435 + RKNN YOLO + 图像保存、模拟机械臂初始化与动作等待的居中流程跑满 12 秒，完成六轮模拟调整，无取帧超时。实际串口打开被强制阻断。退出码 2 的理由为模拟时目标未收敛，不能把它称为真实居中成功。
- 实际部署的 `observe` 模式完成三次 bottle 观察，深度约 0.333 m，ROI 有效比例约 79%–84%。写入守卫仅允许六个 ID 的 PRAD 查询，`commands_executed=0`，真实运动次数为零。
- 六个舵机回读完整且一致：`[1440,1906,1968,680,1500,1112]`，保持用户最后一次调整后的姿态；4/5 号均能读取。

日志在工程外 `restore_backups/center-timeout-kernel-20261002.log`、`d435-gap-sdk-20261002.log`、`center-timeout-mock-tests-20261002.log`、`center-timeout-deployed-tests-20261002.log`、`center-camera-yolo-dry-repeat-20261002.log`、`center-after-observe-20261002.log`，图像和事件见对应 `*-artifacts-20261002/`。

当前仍未验证真实运动过程中的 USB 稳定性和居中收敛。下一步建议经现场安全确认后，以现有脚本 `--prepare_center_pose false --center_duration_s 12` 从当前姿态做短时居中，观察 Servo000/003 调整过程中 RGB-D 与 PRAD 是否持续正常；Servo004 保持 1500，Servo005 保持打开 1112。相机不稳定时停止继续调整并保留姿态。真实运动须先确认周边与相机线缆无干涉，现场能急停；本轮未代替用户执行真实动作。

## 16. 现场确认后的一次真实居中验证及新增阻塞

第 15 节之后，用户明确确认运动安全并授权一次 12 秒真实居中。实际执行现有入口，参数 `--mode center --target_class bottle --dry_run false --enable_arm --serial_port /dev/ttyUSB0 --center_duration_s 12 --prepare_center_pose false`，不重新初始化。运行记录 `debug_logs/center-confirmed-20261002-205041/`，采用 `python3 -u` 与 shell `pipefail` 保留日志和真实退出码。

三个真实调整均完成通信和 PRAD 检查，像素误差依次为 `(141.5,-92.0)`、`(113.5,-64.5)`、`(88.5,-47.5)`。0/3 号指令依次为 `(1419,710)`、`(1402,723)`、`(1389,734)`；4 号保持 1500，5 号保持打开 1112。该次没有再次出现 5000 ms 取帧超时或 USB reset，但最终停在 `target did not become stable within 121 fresh frames`，退出码 2，真实命令数 3。不能称为成功居中；未追加第二次真实测试，也未执行接近、闭爪或完整抓取。

随后只读诊断：相机静止后独立观察 40 帧均识别同一 bottle，从第 5 帧起稳定，后期置信度约 0.90、深度约 0.389 m。六舵机均能读取，最后一次值为 `[1389,1907,1968,718,1500,1112]`；Servo001 两次查询从 1906 到 1907，其余一致。保留图像已下载到 `D:\Agent\orangepi-restore-20261002\center-confirmed-20261002-205041\`，第三次调整前深度约 0.331 m。当前瓶子仍可见，阻塞是运动后同一目标未能满足原追踪保护；原日志不足以确定最初是检测丢失、关联门拒绝、深度跳变还是歧义，不能凭静态重获成功就自动清除旧锁继续运动。

另外，Servo003 指令 734 与稳定回读 718 相差 16 PWM；旧配置允许 40 PWM 到位误差，所以此次逻辑仍判定通过。该差异的硬件反馈/到位语义尚未查清，未擅自修改标定、零点、容差或限位。

在同一个 `d435_yolo_grasp.py` 中追加最小修复：追踪状态变化与持续失败时记录 `TRACKING_STATUS`、关联原因、锁 ID、候选框、类别、置信度和候选深度；121 帧失败信息带上最终状态/原因/候选数量。居中在等待观察和读取舵机后重新检查截止时间，避免等待耗尽 12 秒后仍发送下一步动作。保留原追踪门和动作点位，不自动重置追踪、不放宽阈值。

同一安全测试文件新增两项：延迟观察超过居中截止时间时不得发运动，无法获取目标时必须报告明确追踪原因。pipeline 测试增至 82 项，临时副本及实际部署均在禁止真实串口打开的条件下通过。追加修改前备份 `center-tracking-before-20261002-205946.tar.gz`，部署 SHA 记录 `center-tracking-deployed-20261002.json`；测试日志 `center-tracking-mock-tests-20261002.log`、`center-tracking-deployed-tests-20261002.log`，静态追踪诊断 `center-after-motion-tracking-20261002.log`。

下一步最值得恢复的是居中调整后的同一目标重新关联，并核对 Servo003 实际到位读值。当前软件安全修复已完成；新日志尚未在第二次真实运动中验证。下一次真实运动应单独取得现场确认，先观察新日志指出的具体门，不直接升级到自动抓取。

## 17. 2026-10-02 Viewer RGB 的 `/dev/video4` 打不开：已恢复

用户报告 `rs2_open_multiple` / `map_device_descriptor Cannot open '/dev/video4'`。检查时 D435 以 USB 3.0 5000M 在线，当前 `/dev/video0`–`/dev/video5` 已存在，RGB 对应 `6-1:1.3/video4linux/video4`。原 Viewer PID 9121 从 20:37:57 开始运行，实际加载系统 `/usr/lib/aarch64-linux-gnu/librealsense2.so.2.56.5`；此前 Python 相机诊断加载隔离的 RSUSB 2.56.5。旧 Viewer 保留会话时两种后端交替操作，是旧视频节点失效的明确线索。RSUSB 与 V4L2 之间的内核驱动脱附/重新附着机制见 [SDK 官方记录](https://github.com/realsenseai/librealsense/wiki/Release-Notes)。该 Viewer 启动晚于 20:23 的最初 USB reset，因此不能将先前 USB 重置一并归因于 Viewer。

已备份 `~/.realsense-config.json` 后，仅关闭确认身份的旧 Viewer。RSUSB RGB-D 640×480 / 30 fps 连续 60 帧通过；用系统头文件和系统 SDK 编译的工程外 C++ 相机诊断也连续 60/60 对 RGB-D 通过，均未打开机械臂串口。测试日志分别为 `restore_backups/viewer-backend-camera-check-20261002.log` 和 `viewer-native-camera-check-20261002.log`。

不能直接用隔离 RSUSB 库替换系统 Viewer 的动态库：虽然版本同为 2.56.5，系统 Viewer 需要该裁剪构建未导出的 `rsutils::type::ip_address` 符号。最终保留原 Viewer 与自身匹配的系统 SDK，不升级依赖、不替换 SDK 或相机参数。

新增 `scripts/run_realsense_viewer.sh`：检查旧 Viewer 以及已知相机/机械臂相机脚本是否运行，然后为 Viewer 优先选择系统库，避免继承已 source 的 RSUSB 动态库路径。使用完整命令行匹配 Viewer，避免进程名超过 Linux 15 字符匹配限制。脚本语法检查通过；已有 Viewer 时再次启动返回 2 并说明原因，不启动第二个进程。该入口不会访问机械臂串口。

已从原 Viewer 的 DISPLAY / XAUTHORITY 环境重新打开系统 Viewer，PID 10983，动态库映射确认使用系统 SDK；用户随后明确回复“能看到彩色画面”。此次 RGB 打不开已恢复。Viewer 启动记录中的 CUDA/GL 探测信息没有妨碍已确认的彩色显示，未据此改动机器人运行环境。

`指令合集.md` 增加单独预览入口与互斥使用说明：桌面终端运行 `bash ~/rk3588_ai/scripts/run_realsense_viewer.sh`；只有 SSH 时可用 `DISPLAY=:0 bash ~/rk3588_ai/scripts/run_realsense_viewer.sh`。运行相机/YOLO/机械臂脚本前关闭 Viewer；预览时停止相机脚本。不要把 `/dev/video4` 写死为摄像机身份。

备份：`restore_backups/viewer-backend-before-20261002-210920/` 含原 Viewer 配置和 GUI 环境；`viewer-project-before-20261002-211018/` 含修改前指令和报告。修改文件仅新增 Viewer 启动脚本、更新指令和本报告；未修改相机或机械臂控制代码，本次没有真实运动。

## 18. 2026-10-02 持续视觉追踪与 SSH 浏览器调试

原指令 `center --center_duration_s 12 --no_show` 有 12 秒的单次居中时限，且关闭桌面画面。第 16 节实机提前退出另有目标关联失效原因；增加时长不能证明已修复该次关联失效。

本次保留原入口和控制器，增加 `track` 选项：

- `arm_grasp_pipeline/tools/d435_yolo_grasp.py`：增加 `track`、`--track_duration_s`（默认 60，最大 120 秒）、`--debug_port`。必须 `--prepare_center_pose false`，只从当前姿态开始。单帧观察选项用于追踪期间持续显示，原居中/抓取的等待逻辑保留。模拟追踪仅在内存中将夹爪初值设为已打开的 1112，不修改配置或硬件。
- 新增 `arm_grasp_pipeline/visual_tracking_debug.py`：复用 `PWMVisualCentering`/`ArmMotion`，000/003 每轮最多 30 PWM，004 保持 1500；005 必须已打开，程序不会打开夹爪。居中后继续观察；短暂丢失/歧义不发动作；锁过期、身份变化、旧帧或限位饱和后保持姿态，画面继续显示，禁止自动重置锁。
- 仅允许 `#00[0-5]PRAD!` 写入的只读诊断：六轴查询约 0.800 秒，读到 `[1389,1906,1968,734,1500,1112]`。003 本次为 734，先前 718 的原因未证实，不改标定或容差。新增追踪先完成 PRAD，再取得用于动作的新 RGB-D，保留原 1 秒新鲜度门。
- HTTP 预览仅监听板端 127.0.0.1，经 SSH 隧道供本机浏览器使用。显示 RGB/深度、检测框、目标锁、中心死区、误差箭头、深度、真实/模拟标记、PWM、下一步和剩余时间。接口只支持查看/停止，没有启动动作或重置锁功能。停止不发后续运动或 PDST；已发送动作可能完成，不能代替现场急停。连接断开时标明最后一帧非实时。
- 新增 `arm_grasp_pipeline/tests/test_visual_tracking_debug.py`：覆盖丢失、锁过期、时限、停止、慢 PRAD 的查询顺序、旧帧、夹爪状态、居中持续观察、限位、时长及 HTTP/JPEG/停止接口。pipeline 93 项 mock 测试通过，禁止真实串口打开。
- `指令合集.md` 增加持续追踪、模拟、SSH 转发说明，保留原 12 秒命令。

首次部署被自动审批拒绝，原因是候选同步未保留本地较新实现的 close/lift 夹爪校准检查；该次未写正式工程。安全替代保留该检查，并在较旧板端 `grasp_state_machine.py` 补充等价的 `require_real_close_calibration`，未改任何标定值，未执行抓取。新增追踪不会进入 CLOSE/LIFT。对应额外备份 `visual-track-calibration-before-20261002-215053.tar.gz`。早期一个 mock 测试时钟固定导致测试循环，只终止确认身份的模拟测试进程，修正后通过；未打开硬件串口。

真实 D435＋RKNN、模拟机械臂、强制禁止串口打开的预览运行满 120 秒：识别到 bottle、深度约 0.240 m，无取帧超时。模拟 PWM 不会改变真实画面，因此模拟到限位后 HOLD，仍显示至时限，退出码 2；不能称为实机居中成功。本机取得并检查 HTTP JPEG/状态，已打开浏览器。记录 `restore_backups/visual-track-camera-dryrun-20261002.log`、`visual-track-dryrun-artifacts-20261002/`、`visual-track-mock-tests-20261002.log`。

原文件备份 `restore_backups/visual-track-before-20261002-212638.tar.gz`；本机 `D:\Agent\restore-backups\visual-track-20261002\`。部署前比对原字节以保留其他修改。下一步拟从当前姿态执行一次 60 秒真实跟随，不初始化、不接近、不闭爪，沿用全部限位和保护；仍需本次现场安全确认。先前的单次 12 秒授权不延伸到本次持续追踪。

## 19. 2026-10-03 持续追踪、NoMachine 窗口及断网后恢复

本节更新第 18 节的追踪时限、目标重获和预览方式。板端地址已变更为 `10.78.139.224`；Ubuntu 20.04.6 / aarch64 / Python 3.8.10，继续使用原 venv、RKNN 2.3.2 和隔离 RSUSB 2.56.5，未升级依赖。NoMachine 的 XFCE 桌面使用 `DISPLAY=:0` 和 `/home/orangepi/.Xauthority`。本轮网络中断后重新连接成功，正式部署前再次比对原文件字节。

补录昨天的实机结果：经用户单独授权，`debug_logs/track-confirmed-20261002-215512/` 的 60 秒追踪运行到时限、退出码 0；目标出现较晚，仅一次真实调整，PWM 为 `[1403,1907,1968,734,1500,1112]`。该次授权已使用完毕。用户随后自行执行的 `track-window-20261002-220232/` 有五次调整，之后旧锁过期，出现截图中的 `track_switched / reset is required`。蓝框表示检测到 bottle，并不等于旧目标锁允许运动；这解释了有画面、有瓶子但不继续追踪。原记录不足以确定最初关联失败的具体阈值，未将其归因于供电。

本轮局部修改：

- `arm_grasp_pipeline/tools/d435_yolo_grasp.py`：追踪默认 `--track_duration_s 0` 持续运行；加入 `--track_reacquire`、`--window_width`、`--window_height`。OpenCV 使用可缩放窗口，默认 960×520；R 请求重新锁定，Q/Esc/Ctrl+C 停止后保持姿态。GTK 的 `WND_PROP_VISIBLE` 在板端返回 -1，直接当成关闭会导致首帧退出，已使用 `WND_PROP_AUTOSIZE` 兼容判断。增加旧目标与候选深度诊断；追踪中的归档图像改为每 5 秒保存一组，仍每帧更新最新调试图，降低持续运行的磁盘增长。
- `arm_grasp_pipeline/visual_tracking_debug.py`：取消 track 的 120 秒上限。仅在旧锁过期且有一个符合类别、深度有效的候选时自动重建目标锁；重置当帧不发动作，之后仍需原稳定帧、新鲜 RGB-D 和六轴 PRAD。多目标歧义不自动重获；限位时保持并继续观察。保留旧关节范围、每轮 30 PWM、004=1500、夹爪打开校验，以及相机/串口故障时不重试运动的行为。原抓取状态机和 close/lift 校准检查保留。
- `arm_grasp_pipeline/tests/test_visual_tracking_debug.py`：覆盖超过 120 秒的连续运行、过期后安全重获、多目标禁止重获、R 手动重获、窗口缩放和 GTK 属性兼容。
- 新增 `scripts/run_bottle_tracking.sh`：复用现有 Python 入口和 SDK，默认真实持续 bottle 追踪，自动使用现有桌面显示，支持命令行覆盖；拒绝与已知相机/机械臂进程同时启动。不自动初始化、不接近、不闭爪，不启动浏览器。
- `指令合集.md`：按用户要求仅保留第 4 项持续追踪和第 7 项原手动舵机工具；包含直接启动、较小窗口、模拟预览及重新上电后先初始化的说明。
- `RESTORE_REPORT.md`：记录本轮证据、部署与尚未验证事项。

验证及当前状态：

- 候选副本和正式工程的 pipeline unittest 各 98 项全部通过；测试中全局禁止真实串口打开。脚本语法检查通过，close/lift 校准门保留。没有改变标定、动作点位、零点或限位配置。
- 真 D435＋YOLO、模拟机械臂的 NoMachine/OpenCV 预览连续 60 秒，日志观测帧超过 600，最后调试图的相机帧号为 1807。`xwininfo` 确认窗口 960×520；检查了 RGB、深度和状态文字布局。无 5000 ms 取帧超时、无真实运动命令。当前画面朝天花板，未出现 bottle；定时验证因此返回 `no stable target acquired`，不能宣称实机追踪完成。
- 正式启动脚本另以 `--dry_run true --track_duration_s 12` 验证，子进程 `sitecustomize` 强制禁止串口打开，日志确认 `SERIAL_GUARD_ACTIVE`；相机和窗口正常，未检测到 bottle，模拟/真实动作数均为 0。验证进程已结束。
- 独立只读连接通过写入代理限制为 `#00[0-5]PRAD!`，六轴均有回复：`[1500,1501,1500,1500,1500,1500]`。4/5 号本次可读取；夹爪并非追踪需要的打开值 1112，当前姿态也不是桌面观察姿态。本轮没有发送初始化命令。用户进行真实追踪前应按第 7 项在确认路径安全后恢复原观察姿态，再执行第 4 项。
- 本轮未执行真实追踪、接近、闭爪或抬升；修改后的真实伺服效果和长期 USB 稳定性尚未验证。历史 USB 失联、003 指令与回读偏差的硬件根因仍未确认。软件层连续运行与过期锁不恢复已修复，不代表硬件问题根治。

备份和证据位于工程外：`restore_backups/continuous-window-before-20261003-105643.tar.gz`，本地 `D:\Agent\restore-backups\continuous-window-20261003\`；源文件部署 SHA 记录 `continuous-window-deployed-20261003.json`。模拟测试日志为 `continuous-window-mock-tests-final-20261003.log` 和 `continuous-window-deployed-tests-20261003.log`；GUI 记录 `continuous-window-gui-final-20261003.log` / 同名图像目录；启动脚本验证 `continuous-window-launcher-check-20261003.log`；只读查询 `continuous-window-readonly-prad-20261003.log`。下一步最值得验证的是用户初始化后的持续 bottle 伺服跟随及丢失后重获，暂不扩大到抓取。

## 20. 2026-10-03 YOLO 帧率优先：串口等待与视觉循环分离

用户反馈负载不高、追踪时画面帧率低。检查时没有运行中的相机/机械臂程序。最近实机日志 `track-window-20261003-113740`、`track-window-20261003-114540` 的 TRACK 平均间隔分别约 3.912 秒、1.614 秒。原 `run_visual_tracking` 在视觉主线程中执行六轴 PRAD、等待动作时长和动作后回读；这些等待同时阻塞下一次 YOLO 和 OpenCV 显示，CPU 总负载不能反映等待时间。

实际基线剖析：真 D435＋RKNN＋OpenCV，机械臂不连接，150 次视觉观察，排除前 10 次后约 9.49 FPS。平均取帧 8.97 ms、YOLO 全流程 55.10 ms（NPU 36.62 ms）、显示与图像保存 34.21 ms、总循环 105.39 ms。单纯去掉舵机等待仍会受到推理、后处理和调试显示开销影响。

最小修改及原因：

- `visual_tracking_debug.py`：新增单工作线程 `TrackingIO`，每次最多一个 PRAD 或运动任务，禁止指令积压；视觉主线程持续取帧、推理、跟踪和显示。只有查询完成后的新 RGB-D 才能规划下一步；运动完成必须通过原 PRAD 检查。运动线程调用旧函数前再次检查停止请求、目标代次与图像有效期限。丢失/重获使旧查询失效；已发送动作的结果仍必须检查。退出时取消未开始的任务，等待已发送步骤回读结束后才关闭串口，不发送 PDST、不自动重放运动。保留同步方式供诊断，Python CLI 默认 `--track_async_io true`。
- `d435_yolo_grasp.py`：track 默认 RGB 检测画面，`--show_depth true` 可恢复深度伪彩图；真实 RGB-D 对齐和目标深度计算保留。深度伪彩图只影响显示，百分位使用抽样数据；不改变物体深度测量。追踪时只为目标类别计算候选深度，其他 YOLO 类别照常显示。最新调试 JPG 改为每秒保存，归档仍每 5 秒保存；其他运行模式的默认保存行为保留。窗口加入实际 `YOLO fps`、`NPU ms`、`IO` 阶段。
- `tests/test_visual_tracking_debug.py`：新增慢查询/动作期间持续观察、单任务禁止排队、旧帧禁止动作、停止期间禁止发动作、串口异常不重试、退出前验证在途运动结果、RGB 模式与 JPG 节流等测试。
- 同时静态证明原居中器从重启后的 003=1500 直接裁剪至 1100，会产生 400 PWM 跳变，超出原每轮 30 PWM 要求。新增调用处的步长复核，保持画面并提示先初始化；未修改限位、标定或原居中算法。加入回归测试。
- `指令合集.md`：保持仅第 4/7 项，启动命令不变；补充帧率指标、RGB 优先和可选深度图命令。`RESTORE_REPORT.md` 记录本轮证据。未修改启动脚本、SDK、依赖、模型、相机输入分辨率、动作时长或配置点位。

验证结果和边界：

- 候选副本和正式工程各 107 项 unittest 全部通过，真实串口全局禁用；新增异步测试使用带实际等待的模拟通信。语法检查、CLI 默认值检查通过。close/lift 校准门保留。
- 真相机和模型的连续视觉剖析在减少调试开销后约 12.22 FPS；RGB 默认运行 35 秒、448 次观察，约 12.85 FPS。后者场景未检测到稳定 bottle，控制线程未发模拟动作；不能把它当作有运动等待的验证。
- 为保证实际覆盖串口等待，工程外诊断另使用真 RGB-D、真 YOLO推理、合成控制目标 999、模拟 PWM，强制禁止任何真实串口打开。每次模拟查询等待 0.8 秒、模拟运动与回读等待 1.95 秒。异步 30 秒共有 337 次观察、约 11.26 FPS，其中 100 次观察发生在 PRAD 等待中、214 次发生在运动等待中，10 次模拟查询、9 次模拟动作。相同诊断采用同步方式约 0.37 FPS。合成目标只用于工程外诊断，不在生产程序中注入检测结果，也不改变生产跟踪门。
- 测试是顺序执行，场景和 NPU 耗时有所变化，以上 FPS 是本轮实测，不是固定帧率保证。真实机械臂在异步版本下的跟随效果尚未实测；本轮真实运动命令为 0。主要恢复的是等待期间持续 YOLO/显示，机械动作本身的速度未提高。

板端修改前备份：`restore_backups/yolo-fps-before-20261003-115039.tar.gz`；本地 `D:\Agent\restore-backups\yolo-fps-20261003\`。部署按原字节比对，记录 `yolo-fps-deployed-20261003.json`。测试日志 `yolo-fps-staging-tests-final-20261003.log`、`yolo-fps-deployed-tests-20261003.log`。剖析日志/JSON 为 `yolo-fps-baseline`、`yolo-fps-optimized`、`yolo-fps-async-camera`、`yolo-fps-async-probe`、`yolo-fps-sync-probe` 同名前缀文件。下一步由用户按第 4 项运行真实追踪，观察窗口的 YOLO FPS 是否在 IO=PRAD/motion 时持续更新；进一步提高推理峰值应另行分析 NPU、预处理和后处理耗时。

## 21. 2026-10-03 按持续生效的精简原则清理运行路径

用户明确要求“只保留必要的可以实现功能的地方，不要过于臃肿影响运行效率”，并要求后续对话持续遵守。新增项目根目录 `AGENTS.md` 记录该原则、YOLO 帧率优先、最小修改、NoMachine/OpenCV 显示及硬件安全边界。

查明浏览器服务仅由旧 `--debug_port` 分支和一项浏览器测试引用，当前指令合集和启动脚本均不使用。已移除 `visual_tracking_debug.py` 的 HTML、HTTP 服务和浏览器状态接口；停止请求改为直接使用 Event，保留 Q/Esc/Ctrl+C。`tracking_overlay` 直接返回图像，省去每帧重复复制上下文、转换完整目标状态及生成未使用的浏览器状态对象。串口线程退出处理增加幂等检查，避免重复关闭线程池。

`tools/d435_yolo_grasp.py` 删除对应 CLI/导入/启动/关闭分支及重复推理计数器；无窗口、无存图时直接跳过调试绘图。track 保留每秒更新一张 `latest_debug.jpg`，不再生成 RGB、深度、叠加和 ROI 统计归档图；JSONL 动作/状态/异常日志和退出摘要保留。原观察、居中、抓取及固定流程仍可使用，校准、限位、帧新鲜度、深度质量、单任务串口和目标重获检查保留。两份运行源码合计减少约 140 行；删除未执行代码主要改善维护和启动负担，运行开销改善来自减少每帧状态打包、跳过无输出绘图及取消追踪多图归档，不据此承诺新的固定 FPS。

`tests/test_visual_tracking_debug.py` 删除已退役浏览器的测试，停止测试改用 Event；补充无输出不绘图、稳定目标时仅写最新图、不生成深度归档，以及重复退出只验证一次在途动作。候选和部署后的 pipeline 测试各 107 项通过，真实串口全局禁用。工程外相机检查运行真 D435＋YOLO＋OpenCV、模拟机械臂 10 秒，取帧和目标重获正常、退出码 0；14 次动作均为内存模拟，真实运动命令为 0。输出目录仅有最新调试图、事件 JSONL 和退出摘要。没有运行真实初始化或追踪。

指令合集保持仅第 4/7 项，启动命令不变，更新了存图说明。修改前完整源码/文档备份 `restore_backups/slim-before-20261003-153613.tar.gz`，本地 `D:\Agent\restore-backups\slim-20261003\`；旧浏览器实现保留在备份中。测试日志 `slim-staging-tests-20261003.log`、`slim-deployed-tests-20261003.log`；相机日志 `slim-camera-20261003.log`；部署摘要 `slim-deployed-20261003.json`。后续遵循项目约定，仅在有证据且影响现有功能或性能时增加代码。

## 22. 2026-10-03 串口故障不关闭窗口与追踪速度优化

实际日志 `debug_logs/track-window-20261003-154614/` 显示 15 次已确认动作后，下一步六个舵机全部 PRAD 缺失，`ClosedLoopStop` 使主程序退出并关闭窗口；随后 `154749/` 再启动，同样六轴无反馈，运动次数为 0。不是追踪时限触发，脚本已经使用 `--track_duration_s 0`。本轮六轴只读查询均无回复，重新打开串口并延长查询至 2 秒仍无回复；D435、CH340 USB 均在线，故障时段未见内核 USB 掉线证据。当时不能据此判断香橙派供电不足。

用户随后确认“刚才机械臂没电了”。恢复供电后已重新 SSH，六轴只读反馈恢复：旧版 `[1500,1493,1500,1500,1500,1500]`，优化版 `[1500,1495,1500,1500,1500,1500]`。这支持本次无反馈由机械臂断电引起；没有证据证明香橙派无法同时运行 D435 和 YOLO。当前是重启后中立姿态，003=1500、005=1500，不满足桌面追踪起始条件，未自动初始化。

软件慢点有实测证据：故障前真实动作意图间隔为 3.26～3.46 秒；原流程每步等待 1000 ms 动作、150 ms 稳定，两轮六轴 PRAD，以及 150 ms 额外间隔。仅让 YOLO 使用独立线程并不会缩短该控制周期。

本轮最小修改：

- `arm_grasp_pipeline/serial_servo_adapter.py`：PRAD 收到完整且 ID 匹配的 `#NNNPxxxx!` 后立即结束，不再等 80 ms 空闲期；PRAD 不再固定先睡 50 ms，保留完整回复、分片拼接、ID 匹配和超时检查，其他 ASCII 查询保留原行为。恢复供电后的同机只读比较：旧版六轴 0.8075 秒，优化版 0.0656 秒。诊断低层写入只允许 `#00[0-5]PRAD!`，不允许任何运动命令。单次比较不代表固定延迟保证。
- `arm_grasp_pipeline/tools/d435_yolo_grasp.py`：仅 track 增加 `--track_step_ms`，默认 300 ms，可选 200～1000 ms；移除 track 的额外步骤间隔。原 center、初始化、抓取动作时长和磁盘配置点位均未改动。
- `arm_grasp_pipeline/visual_tracking_debug.py`：复用已完整验证的动作后六轴快照，只有代次未失效、状态足够新鲜且下一帧拍摄在回读之后，才用于下一步；不在每步前重复读同一姿态。串口异步查询或已发送动作的验证失败时保持 YOLO/OpenCV 窗口，显示 `HOLD IO`，仅隔时重试 PRAD。单纯查询恢复后重新建立稳定目标锁；已发送动作结果不确定时，修复后需要窗口 R 和新的完整 PRAD、稳定目标才能继续，绝不自动重放旧运动。夹爪未打开时保持观察，不再关闭窗口或自动打开夹爪。居中静止时日志最多每秒一条，动作与故障仍记录。
- `scripts/run_bottle_tracking.sh`：显式使用 300 ms 步进，保持无限时长、当前姿态开始与 NoMachine/OpenCV；更新 R 提示。
- `tests/test_serial_readback.py`、`tests/test_visual_tracking_debug.py`：增加 PRAD 分片和错 ID、无空闲等待、持续串口故障保留观察、查询恢复、新目标/回读先于运动、动作失败不自动恢复、R 恢复、复用快照及夹爪不自动打开的回归测试。
- `指令合集.md`：仍仅第 4/7 项，更新步进时间、故障暂停和 R 恢复说明。`RESTORE_REPORT.md` 记录证据和验证边界。

中断前候选 114 项测试通过，测试进程全局禁止真实串口打开。真 D435＋真 YOLO＋NoMachine/OpenCV，注入持续串口查询异常，运行 25.062 秒仍处理 306 帧，末次显示 11.4 FPS；重复故障没有关闭窗口，0 次运动，最后由测试停止 Event 退出。记录 `restore_backups/tracking-recovery-tests-20261003.log`、`tracking-recovery-video-20261003.log`、`tracking-recovery-video-artifacts-20261003/`、`tracking-recovery-prad-20261003.json`。

修改前备份 `restore_backups/tracking-recovery-before-20261003-160540.tar.gz`；本地 `D:\Agent\restore-backups\tracking-recovery-20261003-160536\`。恢复工作时另创建 `tracking-recovery-resume-before-*.tar.gz` 并记录原字节，部署时再次比对，避免覆盖用户的新修改。最新候选与正式部署验证结果继续在本节补录。

最终验证和部署：恢复后的修改前备份为 `restore_backups/tracking-recovery-resume-before-20261003-183606.tar.gz`，与中断前八个相关文件一致。候选通过语法检查、启动脚本 `bash -n` 和 114 项 unittest；部署前逐文件比对原 SHA-256，保留原权限及所有校准门。正式工程再次 114 项通过，真实串口在测试进程中全局禁止。日志 `tracking-recovery-tests-final-20261003.log`、`tracking-recovery-deployed-tests-20261003.log`，部署清单 `tracking-recovery-deployed-20261003.json`。仅写入本节列出的八个文件，无依赖升级或配置/标定修改。

香橙派本轮重启后，正式工程真 D435＋真 YOLO＋NoMachine/OpenCV、模拟机械臂运行 25.010 秒，处理 266 帧，末次显示 10.6 FPS，窗口持续显示直到测试主动停止；真实运动为 0。场景没有 bottle，因此 PRAD 注入函数未被调用，不能将此轮记为故障恢复或实际跟随验证；故障处理已由前一轮真相机注入测试及本轮 mock 回归覆盖。记录 `tracking-recovery-deployed-video-20261003.log`、`tracking-recovery-deployed-video-artifacts-20261003/`。

硬件安全边界：保留校准门、关节限位、每步最多 30 PWM、004=1500、005 必须已打开、新鲜 RGB-D 和六轴反馈；不修改零点/标定，不自动初始化、靠近、抓取或发送 PDST。查询恢复不等于已验证实际快速跟随效果；本轮尚未运行真实运动测试。相机流本身中断仍使用原安全退出路径，本次已确认并修复的是串口故障导致窗口退出。下一步先由用户按第 7 项初始化，再按第 4 项观察 300 ms 持续 bottle 跟随效果。

## 23. 2026-10-03 减少追踪的停顿与重复取帧等待

用户实测确认持续追踪正常，但仍慢且不流畅。本轮读取正在运行的 `debug_logs/track-window-20261003-184834/`，未打开第二个相机或串口连接，未主动发送运动指令，也未停止用户进程。保存分析时已有 286 次已确认动作，无 `TRACK_IO_FAULT`，相邻动作意图间隔中位数 0.817 秒。先前 214 个完成样本中，指令意图到 motion_end 中位数 0.461 秒，motion_end 到主线程处理完成中位数 0.120 秒；连续调整中仍有约 0.155～0.269 秒的额外间隔。日志有多次短暂目标丢失和稳定计数重置。证据说明本轮主要慢点仍为软件等待与恢复条件，不能由串口无错误推断机械传动或舵机轴响应完全正常。

最小修改及目的：

- `arm_grasp_pipeline/tools/d435_yolo_grasp.py`：仅 track 默认小步由 300 ms 改为 150 ms，可选范围 100～1000 ms；track 的额外动作稳定等待由 150 ms 改为 20 ms，仍等待动作时间完成并做完整 PRAD 检查。track 目标稳定要求由 5 帧改为连续 2 帧，首次取得、丢失后的恢复都仍禁止单帧触发。center/pregrasp/approach/grasp 的原等待、稳定数和配置文件保持原值。关节范围、每步 30 PWM、增益、死区、初始化点位和全部校准门保持原值。
- `arm_grasp_pipeline/visual_tracking_debug.py`：原串口结果仅在下一轮取帧前读取。如果 IO 在当前推理期间完成，旧代码仍将当前帧丢作控制用途，再等待下一张图。把原完成/故障检查复用为一个局部函数，在取帧前和推理结束后各检查一次：当前图像严格拍摄于完整回读之后、反馈新鲜、目标稳定且全部原安全门通过时，可立即发下一步；回读晚于采集时仍等待下一张新图。保持单任务、无积压、不重放旧动作及故障保持窗口/R 恢复。窗口和 JSONL 增加 `control_period_ms`，来自相邻两次已确认动作结果被处理的时差，包括暂停时间；该值不是 YOLO 帧率或物理轴速度。
- `arm_grasp_pipeline/tests/test_visual_tracking_debug.py`：补充仅 track 使用新参数、其他动作模式原值不变、原点位/限位/夹爪参数保持、可选较慢步进、反馈在推理中晚到时必须再等新图。两项恢复时序测试改为允许反馈之后的第一张新图立即使用，不再要求额外多等一张；严格大于回读时间的条件由实际执行代码和新旧帧回归共同验证。
- `scripts/run_bottle_tracking.sh`：显式使用 150 ms，保持默认无限时长和当前姿态开始。
- `指令合集.md`：保持仅第 4/7 项，更新 150 ms/20 ms、两帧恢复、动作周期显示及完整命令。`RESTORE_REPORT.md` 记录本轮证据、测试和局限。

隔离候选 118 项 unittest 通过，测试进程真实串口全局禁止；语法检查及 `bash -n` 通过。工程外时序比较顺序模拟同样的每帧 40 ms 取帧＋80 ms 推理、每次完整 PRAD 70 ms：各运行 8 秒，原版 11 次模拟动作、66 帧、间隔中位数 0.7275 秒；新版 21 次模拟动作、66 帧、间隔中位数 0.3630 秒。保留全反馈、30 PWM 和冻结轴检查。这证明调度和等待开销下降，不代表实机已达到相同频率或物理跟随流畅度。本轮不运行第二个真实 D435 或真实运动测试，避免干扰用户现场运行。

原源码和文档备份：板端 `restore_backups/tracking-smooth-before-20261003-185844.tar.gz`，本地 `D:\Agent\restore-backups\tracking-smooth-20261003\`。分析 `tracking-smooth-analysis-20261003.json`；候选测试 `tracking-smooth-tests-20261003.log`；模拟时序 `tracking-smooth-timing-20261003.log/.json`。部署按原字节比对，仅更新本节六个文件；不改正在运行进程的参数。当前旧进程不会热更新：用户聚焦原窗口按 Q 退出，再运行相同 `bash ~/rk3588_ai/scripts/run_bottle_tracking.sh`，才使用新版。下一步观察新日志/窗口的 control 周期与实际机械臂跟随效果，若仍明显卡顿再基于实机结果分析图像处理延迟、控制增益或硬件轴响应。

正式部署验证：六个文件原字节比对通过，保留硬件校准门；正式工程 118 项测试再次通过，记录 `restore_backups/tracking-smooth-deployed-tests-20261003.log`，清单 `tracking-smooth-deployed-20261003.json`。部署后 PID 4852 的用户旧追踪仍正常运行，未中断或热改该进程。

## 24. 2026-10-03 连续更新目标，14 Hz 上限与双倍修正

用户要求修正达到约 13～14 次/秒、幅度翻倍。连接 `10.78.139.224`，只读查看 PID 6082 用户正在运行的 150 ms 追踪及 `debug_logs/track-window-20261003-192320/`：连续调整样本间隔约 480～540 ms，早期 YOLO 9～10 FPS。后续最近 300 次样本，动作结束到主线程处理结果的中位数 138.5 ms，包含串口查询和取帧/推理期间的结果收集等待，不能当作纯串口耗时；采样窗口 YOLO 中位数 6.5 FPS。未停止原进程，未打开第二个相机或串口，也未发送真实动作。

根因：上一版虽然缩短了动作时间，仍以“发指令→等待插值结束→完整回读→结束后新图像”逐步执行，无法达到 14 Hz。仓库官方基线 `firmware/mechanical_arm_official_baseline/User/Components/y_servo/y_servo.c` 的 `pwmServo_angle_set()` 支持重新设置 aim/time/increment，按当前 PWM 开始新的插值；旧 `arm_tracking_demo` 也有按频率非阻塞下发的实现。本次复用原 ASCII 协议和发送函数，不改控制器固件。实机已烧录的固件版本和新的物理跟随效果尚未验证。

修改文件及目的：

- `arm_grasp_pipeline/arm_motion.py`：新增仅用于追踪的 `stream_tracking_assignments`，复用原限位验证和 `send_partial_pwm_command`；仅更新 000/003、附加 004=1500。要求完整六轴反馈，反馈不超过 250 ms、005 已打开、每次修正不超过 60 PWM，拒绝模拟反馈授权真实输出。返回独立 `TrackingWrite` 写入记录，不伪造 MotionResult 成功或动作到达。原固定动作、居中、抓取的阻塞完成验证保持原实现。
- `arm_grasp_pipeline/visual_tracking_debug.py`：原单任务串口线程增加连续分支，发送后立即读取六轴当前状态，不等待 T 时间结束。图像必须拍摄于上次发送之后且不超过 250 ms；允许使用运动中的 RGB-D 做二维居中，不把在途反馈用于抓取的三维到达判断。线程按最高 14 Hz 定时发送，发送前再次检查停止、目标代次和图像新鲜度，只有一个在途操作、不积压、不重复旧帧。目标丢失/歧义、关节限位和故障恢复门保留；通信故障仅重试 PRAD，不重放动作，不确定写入仍需 R 后重新建立状态和目标。退出时等待最后一个 T 时间并只读验证最后目标，不发送 PDST。窗口显示实际发送 `CTRL Hz` 和间隔，暂停时频率回落；终端状态改每秒一条，发送记录保留 JSONL。
- `arm_grasp_pipeline/serial_servo_adapter.py`：仅 PRAD 回复轮询由 10 ms 改为 2 ms；跳过无意义的 sleep(0)，仍按完整且 ID 匹配的回复结束，并保留超时、分片拼接和其他查询的原轮询行为。
- `arm_grasp_pipeline/tools/d435_yolo_grasp.py`：仅 track 默认启用连续更新，最高 14 Hz、100 ms 插值、最大 60 PWM，yaw/pitch 增益由 0.15/0.6 改为运行时 0.30/1.2。磁盘配置、点位、关节范围、死区、标定及夹爪参数不改；保留 `--track_streaming false` 的原 150 ms、30 PWM、原增益模式。连续模式需异步 IO；日志完整保留磁盘，track 内存仅保留最近 256 条，避免无限追踪的内存增长。
- `scripts/run_bottle_tracking.sh`：默认连续更新和 14 Hz/60 PWM，仍无限时长、当前姿态开始、NoMachine/OpenCV 显示。
- `tests/test_serial_readback.py`、`tests/test_visual_tracking_debug.py`、新增 `tests/test_tracking_streaming.py`：覆盖双倍增益/60 PWM、其他动作配置不变、原模式回退、模拟/缺失/过期反馈拒绝、冻结腕/夹爪、非阻塞且不宣称到达、单任务不积压、新帧才修正、丢失停发、串口故障不重放、停止/代次失效拦截，以及退出只读验证不重新发送。
- `指令合集.md`：仍只有第 4/7 项，更新连续追踪、实际 CTRL Hz、默认参数和回退命令。`RESTORE_REPORT.md` 记录本轮结果。

隔离测试和时序：首轮 130 项通过；补充查询轮询、反馈类型、内存上限和停止测试后共 133 项。一次新增延迟回复测试因 FakeSerial 立即返回而未覆盖等待分支，已修正为下一轮询 tick 才回复。最终候选、正式部署结果和摘要继续补录。所有测试全局禁止真实 `serial.Serial`，不运行相机或真实机械臂。

工程外模拟相同 14 FPS 新图像、45 ms 推理/显示工作和 3 ms 每次 UART 响应，模拟真实 PWM 逐步插值，使用真实 Python 线程和原高层/串口函数：各运行约 4 秒，旧版 12 次发送、56 帧、平均 3.00 Hz，中位间隔 352.94 ms；新版 51 次发送、56 帧、平均 13.46 Hz，中位间隔 72.16 ms。结果为 `restore_backups/tracking-stream-baseline-timing-20261003.json`、`tracking-stream-new-timing-20261003.json`。确定性测试在 65 ms 完整回读、14 FPS 条件下也能达到 13～14 Hz；较慢图像或通信时不重复旧图凑频率。这里的频率是模拟串口写入频率，不代表实机轴响应、编码器速度或实际相机一定达到 14 FPS。

修改前备份：板端 `restore_backups/tracking-stream-before-20261003-1937.tar.gz` 和对应九文件 SHA-256 清单 `tracking-stream-before-20261003.json`；本地 `D:\Agent\restore-backups\tracking-stream-before-20261003-1937\`。候选在工程外 `tracking-stream-staging-20261003/` 验证，基线另存 `tracking-stream-baseline-20261003/`，时序脚本也仅放工程外。部署前再次逐文件比对原字节，保留原权限和用户修改。新代码需用户聚焦旧窗口 Q 退出后重新运行第 4 项，正在运行的旧进程不会热更新。

本轮未执行真实运动测试。下一步最有价值的是用户按第 4 项重启，观察实际 CTRL Hz、目标丢失次数和物理跟随；若 YOLO 新帧不足 14 FPS，实际发送不能保证 14 Hz。软件中不存在追踪时长上限，但图像/通信故障仍暂停发动作，实际运行依赖相机、控制器、供电和可用存储。

正式结果：最终候选 133 项测试通过（2.045 秒），正式工程再次 133 项通过（2.064 秒）；语法检查、启动脚本 `bash -n` 及本轮 Git 空白检查通过。部署前九个已有文件全部匹配原 SHA-256，新增测试文件此前不存在；共更新十个文件，保留原权限。测试日志 `restore_backups/tracking-stream-tests-final-20261003.log`、`tracking-stream-deployed-tests-20261003.log`；部署摘要 `tracking-stream-deployed-20261003.json`。部署后原 PID 6082 仍在运行，未中断现场追踪；待用户 Q 退出再启动新版。

## 25. 2026-10-03 修复发送前反馈过期导致的永久暂停与绿框丢失

用户重启连续模式后反馈不能追踪，绿色锁定框和指向目标的绿线消失。只读查看新进程 PID 8085 和 `debug_logs/track-window-20261003-200712/`：已记录 11 次写入，随后 `TRACK_IO_FAULT` 为 `MotionSafetyError: tracking feedback is stale`，`rearm_required=true`。此前 `200527/` 同样触发此错误。暂停后 YOLO 仍以 0.8～0.9 置信度识别单个 bottle，但状态长期为 `track_switched`、bbox=null。没有证据表明 YOLO 不工作。

已确认软件根因：第 24 节的 250 ms 检查在 `ArmMotion.stream_tracking_assignments` 的实际发送函数之前执行，缓存状态可能在主线程检查后、串口线程执行时过期。原恢复处理把此发送前失败和已发动作的串口异常一律视为“动作结果不确定”，要求人工 R；故障分支也会阻止自动目标重锁。目标过期后因此一直没有可用 bbox，原叠加函数自然不画绿框/绿线。这是新版软件分类错误，不是删除了绿线绘制，也不能据此判断供电不足。

最小修改：

- `arm_grasp_pipeline/arm_motion.py`：发送前缓存过期改用明确的 `TrackingFeedbackExpired` 类型，仍在任何运动字节写入之前拒绝执行，不放宽 250 ms 阈值或限位。
- `arm_grasp_pipeline/visual_tracking_debug.py`：串口线程只将这种已证明未发送的过期异常转换为“本轮跳过”。主线程同时丢弃缓存和当前迭代的快照，重新发起完整 PRAD，再使用新图像继续；不设串口故障/R 锁，不重放旧目标。真正写入异常和已发送后的查询异常仍走原停止/R 保护。绿框/绿线继续取实际 TargetTracker 的当前稳定 bbox，舵机命令继续取相同 bbox.center，无画面伪造或无目标动作。
- `arm_grasp_pipeline/tests/test_tracking_streaming.py`：增加发送前过期不触发写入、刷新完整状态无需 R 恢复、真实写入异常不能吞掉、使用实际 TargetTracker 丢失后重新锁定、绿框/绿线端点与 PWM 修正中心一致的回归。测试指出刷新时还必须清除当前循环已取出的旧快照，已一并修正。
- `指令合集.md`：仍仅第 4/7 项，明确绿线含义和发送前反馈过期自动刷新行为；启动命令不变。`RESTORE_REPORT.md` 记录根因和验证。

备份：板端 `restore_backups/tracking-relock-before-20261003-2014.tar.gz`、五文件原字节清单 `tracking-relock-before-20261003.json`；本地 `D:\Agent\restore-backups\tracking-relock-before-20261003-2014\`。只读分析 `tracking-relock-analysis-20261003.json`；隔离候选 `tracking-relock-staging-20261003/`。测试全局禁止物理串口打开，不运行第二个相机或真实运动，不停止用户现场进程。候选与正式验证结果在本节继续补录。下一步用户 Q 退出旧进程，再启动第 4 项，观察 bottle 重新稳定锁定后的绿框、绿线和 CTRL Hz。

正式验证：最终候选 138 项通过，正式工程再次 138 项通过；语法和 Git 空白检查通过。五个已有文件部署前原字节全部匹配，权限保持。日志 `restore_backups/tracking-relock-tests-final-20261003.log`、`tracking-relock-deployed-tests-20261003.log`，最新清单 `tracking-relock-deployed-20261003.json`。原 PID 8085 保留运行，本轮没有真实运动验证；14 Hz 上限、60 PWM、双倍增益、100 ms 插值和 NoMachine/OpenCV 显示保持第 24 节设置。

## 26. 2026-10-03 纯视觉追踪灵敏度修复

用户确认转动速度已足够，但瓶子出现后间歇不跟随。只读检查现场 PID 8962 与 `debug_logs/track-window-20261003-202717/`，初次约 290 秒样本有 370 次 TRACK_STREAM_WRITE、345 次 TRACK_HOLD、30 次重新锁定，没有 TRACK_IO_FAULT。暂停包括目标漏检、关联不稳定、深度无效、关联失败及多瓶歧义。没有打开第二路串口或相机，也没有停止用户进程。

已证明的软件阻塞：原纯追踪复用了抓取的深度有效性与 0.08 m 深度关联门槛。63 条单候选关联失败样本中，17 条仍满足框重叠与大小条件，却单独被深度跳变拒绝。例如第 603 帧 IoU 0.68、中心移动 30.8 px、深度变化 0.305 m；第 982 帧 IoU 0.76、移动 38.1 px、深度变化 1.603 m。RGB 框持续重叠而深度不稳定，足以说明二维跟随不应依赖该门槛，但不能据此推断电压或物理供电故障。此外，漏检后重新等待两帧，以及中心各方向 36 px 的死区，会增加反应延迟。

最小修改与文件：

- `arm_grasp_pipeline/target_tracker.py`：增加可选深度关联开关与已确认目标的恢复帧数，默认仍保持旧抓取行为。RGB 追踪要求框重叠并保留大小、类别、歧义和新鲜度检查。已确认目标短暂漏检后，唯一匹配框一帧即可恢复；首次锁定、过期重锁仍需两帧，丢失帧本身绝不作为运动目标。
- `arm_grasp_pipeline/tools/d435_yolo_grasp.py`：仅 track 的运行时配置采用 RGB 关联、单帧短暂恢复、18 px 死区。纯追踪重新锁定要求 RGB 候选选择明确，复用原位置与置信度评分及歧义差值，不再强制画面仅有一个 bottle；显示的深度不被上一帧深度跳变检查阻断。磁盘配置、初始化姿态、限位、标定、TCP、夹爪和抓取流程未改。
- `arm_grasp_pipeline/visual_tracking_debug.py`：二维 yaw/pitch 跟随不再因深度 ROI 无效而暂停；运动仍需稳定目标、新图像、完整且新鲜的六轴反馈。接近和抓取继续由原状态机验证深度。
- `arm_grasp_pipeline/tests/test_target_tracker.py`、`tests/test_visual_tracking_debug.py`：覆盖深度跳变与孔洞、已确认与未确认目标的不同恢复行为、过期重锁两帧、多瓶歧义与非重叠框停发；使用实际深度估计器和全黑深度图贯通 RGB 观察到模拟舵机调用，并验证其他动作模式配置不变。
- `指令合集.md`：仍只保留第 4/7 项，说明 RGB 跟随、18 px 死区及短暂漏检一帧恢复。启动命令不变。

本轮保持 14 Hz 上限、60 PWM、0.30/1.2 增益和 100 ms 插值，未提高运动速度或绕过限位。YOLO 与 OpenCV 仍用原路径，不引入新依赖、线程或逐帧存图。多瓶身份不明确、没有 bottle 检测、过期图像、通信故障或已达限位时仍可能暂停；这不应误报为所有可见瓶子都能立即跟随。

修改前备份：板端 `restore_backups/tracking-sensitive-before-20261003-2035.tar.gz` 与七文件原字节清单 `tracking-sensitive-before-20261003.json`；本地 `D:\Agent\restore-backups\tracking-sensitive-before-20261003-2035\`。只读分析保存 `tracking-sensitive-analysis-20261003.json`；隔离候选为 `tracking-sensitive-staging-20261003/`。验证全局禁止物理 `serial.Serial`，不执行真实运动。测试和正式部署结果继续补录。

下一步：用户在旧 OpenCV 窗口按 Q 退出，再运行第 4 项；从同一当前姿态观察瓶子小幅移出死区、短暂遮挡再出现以及深度无效时的跟随。无需为本次更新重新初始化；多瓶歧义和真实通信写入故障的保护继续有效。本轮尚未验证新的物理跟随效果。

初版候选和正式工程均通过 148 项软件测试。随后只读查看仍在运行的旧进程，20:53 的第 17070 帧显示主 bottle 置信度 0.93、框 `[379,2,502,319]`，左边缘第二 bottle 置信度 0.72、框 `[0,13,37,312]`；旧锁长期处于 track_switched。该主目标与边缘候选按原规则评分差距明显，但重锁前的候选数量硬限制仍阻止恢复。追加最小修复：TargetTracker 提供无状态修改的 `can_acquire`，与 `_acquire` 共用原排序，采用原 0.08 歧义差值；track 的自动重锁和重锁后等待都改为检查选择是否明确。原非追踪模式仍要求单个且有有效深度的候选。增加实际 RGB-D 观察、过期重锁、明确双候选恢复和同分双候选停发的模拟回归。未调 YOLO 置信度阈值或忽略第二瓶子。

正式验证（灵敏度最终版）：隔离候选 152 项通过（2.301 秒），正式工程再次 152 项通过（2.300 秒）；语法和 Git 空白检查通过。七个文件部署前均匹配备份或上一部署清单，权限保持；本地与板端按 LF 规范化后的七文件摘要一致。最终日志 `restore_backups/tracking-sensitive-tests-final-20261003.log`、`tracking-sensitive-deployed-tests-final-20261003.log`，摘要 `tracking-sensitive-deployed-20261003.json`；中间 148 项版本摘要另存 `tracking-sensitive-intermediate-148-deployed-20261003.json`。原现场 PID 8962 未停止，旧进程不会热更新；新版本需用户 Q 退出再运行第 4 项。本轮没有真实运动验证，尚需现场观察新的灵敏度和跟随效果。

## 27. 2026-10-03～04 复用旧瓶子抓取流程，保持已完成的追踪不变

用户确认追踪已完成，要求不要再改追踪，新增瓶子深度抓取；安全闭合 PWM 回答为“未测”。本轮不执行真实运动、不闭爪、不改标定/限位/TCP/点位。板端 Ubuntu 20.04、aarch64、Python 3.8，原 RKNN Lite 环境和 RSUSB 2.56.5 继续使用，不新增依赖。Git 基线 `35c762d4cdb8e2878dbd3745bb59530518827df0`，板端项目不是 Git 仓库。

保护现场：修改前已在板端工程外创建完整备份 `~/restore_backups/grasp-full-before-20261003-2110.tar`，2255349760 字节，tar 退出 0；核对归档中的原 `bottle_demo.py`、报告及指令与现场字节一致。源码快照 `grasp-board-source-before-20261003.zip`；本地原三文件备份 `D:\Agent\restore-backups\bottle-grasp-before-20261003-2135\`。10 月 4 日重连 IP `10.78.139.224`，修改前再次核对三个已有文件及 23 文件冻结清单，均无变化，不覆盖用户现场改动。

代码考古与根因：板端已有 `BottleGraspDemo` 实现居中、远处深度锁定、110 mm 预抓取、RGB 守护的每步 8 mm 接近、最后 6 mm 插入、闭爪与 15 mm 试抬升。复用其调用关系、原串口 ASCII 协议、六轴 PRAD、运动学和规划函数，未重写控制系统。追踪入口不引用此旧瓶子模块；追踪启动脚本、主程序、串口模块、运动模块和配置保留原字节。板端部分通用状态机与本地版本不同，因此不整体覆盖工程。

安装几何的只读计算：使用现有矩阵，将闭爪 TCP 转到彩色相机坐标，结果约 `[0.024583031, 0.025689780, 0.059402965] m`；当前可靠深度下限为 0.17 m。相机 Z 深度不能直接当夹爪距离，也不能保证最后接触前仍有可信 D435 深度。此入口保留旧近场 fallback：瓶子静止，远处坐标经手眼转换与原补偿保存在基座坐标系，后续使用新 RGB 身份检查及六轴 PWM/FK 估算距离，界面明确显示 TARGET ESTIMATE 与锁定时间。它不是全程新深度闭环，不能保证移动瓶子的近场抓取，且 PWM 并非实际轴编码器。

已修改文件及原因：

- `arm_grasp_pipeline/bottle_demo.py`：增加可选图像观察回调、可选禁止初始化/搜索扫描、连续两组深度锁稳定检查；默认保持旧调用行为，新入口显式使用安全选项。把原位于 return 后不可达的高度补偿一致性检查移到构造阶段。真实闭爪在流程开始及闭爪边界检查开/闭端点已标定且两套端点值一致，未测时拒绝；不改旧点位和业务顺序。
- 新增 `arm_grasp_pipeline/tools/bottle_depth_grasp.py`：独立抓取入口，默认 dry-run、从当前姿态开始、只选 bottle；提供纯只读 observe_only 模式和分段 center/pregrasp/approach/lift。复用旧 planner/视觉/回读，在单个串口任务等待期间由主线程维持 YOLO/OpenCV，不积压运动，不重放动作。摄像头预检成功后才连接真实串口。新增入口禁止旧额外抬升，15 mm 试抬升仅报 RGB 附着候选，摘要 `grasp_success_confirmed=false`。内存日志上限 256，每秒仅保存最新图；清理失败会报错并继续释放其他资源。
- 新增 `scripts/run_bottle_grasp.sh`：独立启动、单程序设备占用检查、原 RSUSB 环境、NoMachine 的 OpenCV 960×520 可缩放窗口，无浏览器；默认模拟接近，真实运动需显式参数。
- 新增 `arm_grasp_pipeline/tests/test_bottle_depth_grasp.py`：15 项纯软件测试，贯通实际旧 IK/规划与模拟串口，包含完整模拟抓取、接近不闭爪、无目标/无深度/两帧深度不稳定停止、未测闭爪前置拦截、配置不变、异步回读时保留预览、相机失败不打开串口及完整资源清理、GUI/Q 和只读模式绝不调用运动。
- `指令合集.md`：保留第 4/7 项原内容，增加第 8 项只读测距、模拟抓取与经现场确认后的分段接近命令，明确近场估算、当前闭爪阻塞与退出语义。本报告记录证据与尚未验证部分。

验证：工程外复制板端原项目后打上候选，最终 167 项 unittest 通过（2.539 秒）；本地完整源码隔离快照 184 项通过（2.605 秒）。所有测试全局禁止物理 serial.Serial；compileall、配置读取和启动脚本 bash -n 通过。初次新增“不稳定深度”模拟数据在两次锁定前都加了相同偏移，未产生预期两帧差异，已修正夹具；本地快照初次遗漏一个 .sh 测试输入，补齐后通过，没有修改旧测试来掩盖故障。

只读实机验证：10 月 4 日设备列表存在 D435 USB 3 和 CH340 `/dev/ttyUSB0`，没有追踪或 Viewer 进程。隔离入口外层把串口 write 限定为精确 `#00[0-5]PRAD!`，任何其他字节会在写入前拒绝。首次暴露新预览首帧 barrier=-inf 被 RealSense 新鲜度检查拒绝，导致画面退出；改为初始化时的有限 monotonic 时间，增加检查并复测。复测 RGB＋对齐深度＋RKNN 推理、NoMachine 窗口成功，完成三轮六轴回读，只写入 18 条 PRAD，退出 0，没有任何运动/夹爪/PDST 字节。日志 `restore_backups/bottle-grasp-observe-fixed-20261004.log`，图像及事件 `restore_backups/grasp-observe-fixed-20261004/`；下载的图像人工核验正常，截图显示 YOLO 10.8 fps、NPU 35.9 ms，这只是该采样窗口的显示值。

实机当前回读 `[1500,1504,1500,1500,1500,1500]`，相机朝天花板，没有稳定 bottle；因此只证明相机、推理、窗口、真实六轴查询可用，尚未证明这次瓶子深度/TCP 距离或实机接近准确。新增入口要求夹爪已打开 1112，不会偷偷将当前 1500 改为打开。真实 lift 在相机/串口打开前被闭合标定门阻止；旧 2000 不能视为这只瓶子的安全夹持端点，不自动修改配置标志。

下一步：现场确认安全后按第 7 项初始化并放置单个静止瓶子，先运行第 8.1 项只读核对原始深度与换算夹爪距离；随后获运动授权逐段验证预抓取和保持开爪的接近。另测安全闭合 PWM/瓶子接触宽度，得到有效记录后再开放闭爪及 15 mm 试抬升。未验证真实抓取成功、碰撞路径、夹持力、装载后的标定精度或近场静止假设。

正式部署结果：三个已有文件均再次匹配原备份 SHA-256，三个新增文件此前不存在，逐文件替换并保留已有权限；指令合集原第 4/7 项及报告原内容逐字保留。冻结清单除获授权修改的旧抓取模块之外，其他 22 文件全部保持原字节。正式工程 167 项测试再次通过（2.571 秒），bash -n 与配置读取通过，安全闭爪状态仍为 false；日志 `restore_backups/bottle-grasp-deployed-tests-20261004.log`，六文件部署清单 `bottle-grasp-deployed-20261004.json`。当前仅请求一次 5 秒初始化加只读测距的现场授权，尚未执行该真实动作；接近、闭爪和抬升不在此次请求范围内。

## 28. 2026-10-04 初始化后完成实机瓶子只读测距

用户报告已自行初始化并要求开始测距，因此未执行此前提议的初始化动作。发现用户追踪 PID 5620 正在占用相机/串口；确认原退出路径只完成在途步骤和 PRAD、不重放运动、不发送 PDST 后，以 SIGINT 正常停止追踪，保持姿态，再独占设备执行 observe_only。追踪源码与启动脚本未修改。

本次运行 `debug_logs/bottle-distance-20261004-120913/`：外层串口 write 严格仅允许精确 `#00[0-5]PRAD!`，20 轮观测共 120 条查询，所有轮次均识别到稳定 bottle 且获得可信深度，没有深度拒绝，退出 0。相机深度中位数 0.207 m，范围 0.206～0.207 m；按现有运动学、手眼、闭爪 TCP 参考点及旧抓取补偿换算，TCP 到规划抓取中心距离中位数 0.171098 m，范围 0.170104～0.171232 m。基座目标坐标中位数 `[0.205411,-0.029281,0.088110] m`，20 次坐标最大两两差 1.679 mm。此差值仅为重复性，不代表绝对测距/标定误差；未用尺距独立核对，且距离包含旧 32 mm 瓶身中心补偿与 40 mm 高度补偿，不是夹指到瓶子表面的直接间隙。

六轴查询为 `[1442,1909～1911,1968,670,1500,1112]`，4 号固定，夹爪已开；没有发送新的运动、闭爪或力矩释放指令。图像人工核验：bottle 置信度 0.92、绿框和绿线、对齐深度伪彩图、READ ONLY 及 171.1 mm 显示正常。完整证据为该目录的 `events.jsonl`、`console.log`、`wire_audit.json`、`distance_summary.json` 和 `latest_debug.jpg`；本地核验图 `D:\Agent\restore-backups\bottle-distance-20261004-120913.jpg`。

随后使用已部署第 8.1 项入口持续显示只读测距窗口，无时长上限，PID 6048，目录 `debug_logs/bottle-grasp-20261004-121300/`；NoMachine 中聚焦窗口按 Q/Esc 退出。本轮只追加报告，修改前板端报告单独备份 `restore_backups/bottle-distance-report-before-20261004-121348.md`，本地备份 `D:\Agent\restore-backups\bottle-distance-before-20261004\RESTORE_REPORT.md`。真实接近、闭爪和抬升仍未执行，安全闭合端点仍待测定。

## 29. 2026-10-04 自动抓取就绪检查：当前摆放不适合旧接近姿态

用户询问是否可以实现自动抓取。使用第 28 节实测目标和实际 PWM，在不打开任何相机或串口的独立进程中调用原 IK/规划函数预演，未修改任何点位、标定或限位，也未发送运动。110 mm、40°预抓取位置有逆解且 PWM 在限位内；第一步 8 mm 接近可规划。第二步（余量 94 mm、俯仰 35°）无 TCP IK 解，按原解析式诊断所需 PWM 为 `[1434,1879,2503,1163]`，2 号要求 2503 超过允许上限 2490，因此原规划器正确拒绝。

更进一步，当前目标的最终水平姿态要求主体两连杆端点距肩关节约 16.9 mm，小于两连杆长度差形成的几何最小距离 65 mm；即便放宽 PWM 也不能使这一水平终点在该模型下可达。因此当前瓶子摆放太近，不能直接完整执行旧水平抓取流程。该结论依赖现有已标定几何与当前抓取中心补偿，并非供电或设备故障诊断。

仅在离线模型中沿原基座水平接近方向把目标向外平移：0/50/80/100 mm 的旧姿态序列存在无逆解，120 mm 的序列触发原单步 PWM 限制；150 mm 的 110 mm 预抓取＋13 个接近位置在现有 IK、逐关节限位、单步 120 PWM、5～10 mm 位移检查中通过。可将“瓶子远离机械臂底座约 15 cm”作为重新摆放的参考，随后必须重新只读测距和规划核验；离线通过不证明碰撞、RGB 再识别、最终插入、闭爪或抬升安全。未改旧姿态以强行抓取当前不可达位置。

证据保存在 `debug_logs/bottle-distance-20261004-120913/offline_pregrasp_check.json`，包含逐步逆解、越限 PWM、终点几何与摆放对比。原只读窗口后来退出 130，未自动重启。当前完整自动抓取仍有两个明确阻塞：当前摆放的旧水平抓取姿态不可达；安全闭合 PWM 未测定。下一步先重新摆放并验证可达接近轨迹，再取得现场授权做开爪接近与安全夹持测量。本轮只追加报告，不修改生产脚本。

## 30. 2026-10-04 抓取预检、同区域测距修复与分次授权的开爪动作

用户要求继续工作，并明确确认现场安全、授权一次 5 秒开爪预抓取；后续另回复瓶子已向外移动并保持静止。授权不包含真实分步接近、闭爪或抬升。本轮恢复 SSH `10.78.139.224`，未初始化，不修改追踪、标定、TCP、限位、原动作点位或依赖。

保护现场：本地 `D:\Agent\restore-backups\grasp-preflight-before-20261004-153628\`，板端 `~/restore_backups/grasp-preflight-before-20261004-153828.tar.gz` 与 `grasp-preflight-original-20261004.json`；第二次修改前保存本地 `grasp-center-depth-before-20261004-1603/`、板端六文件 `grasp-center-depth-before-20261004-1603.tar.gz` 和 SHA-256 清单。部署逐文件核对当前摘要，不覆盖现场变化，保留权限。

确认并修复两个软件问题：

- 旧流程逐点规划，可能先执行预抓取与前几个接近动作，之后才发现剩余点位无逆解或越限。`arm_grasp_pipeline/bottle_demo.py` 增加可选 `preflight_profile`；新抓取入口启用，在首次预抓取写入前按量化 PWM/FK 检查所选阶段全部旧开爪点位、原关节限位、5～10 mm 位移、单步 PWM 上限及末段水平约束。预抓取模式只检查唯一预抓取点，接近模式检查预抓取及 13 个接近点。此检查不执行运动，也不代替后续新图像、PRAD、目标跳变或碰撞核验；旧调用默认不变。
- `BottleDemoVision` 原配置在 bbox 高度 14% 的瓶盖区域取深度，`_target_lock` 却沿 bbox 中心像素反投影。真实 8 轮只读核对中，瓶盖约 0.300～0.302 m、中心约 0.342～0.343 m，中心区域有效深度比例约 99%；两像素若共用同一 Z，射线端点相距约 44 mm，这不是独立测得的绝对标定误差。新 `tools/bottle_depth_grasp.py` 仅在其内存配置中把采样比例设为 0.5，使深度取值与中心投影一致；中心深度缺失时拒绝生成远处锁，不借用瓶盖值。原配置文件、旧瓶盖参考实现及追踪保持原字节。

修改文件：上述两个 Python 文件、新 `tests/test_bottle_depth_grasp.py`（新增 5 项回归，总计 20 项）、`指令合集.md` 的第 8 项及本报告。第 4/7 项原文保留。回归包含实测不可达后续点位在第一步前停止、首个预抓取无解时零运动、仅预抓取模式只执行一包，以及有瓶盖深度但中心无深度时拒绝远处抓取。未增加逐帧计算、依赖或其他线程；完整预检仅在远处锁完成后运行一次。

验证：预检候选 170 项通过（2.863 秒），正式 170 项通过（3.021 秒）；同区域测距最终候选 172 项通过（2.752 秒），正式 172 项通过（2.733 秒）。所有 unittest 全局禁止物理 serial.Serial。compileall、bash -n、配置读取及 Git diff --check 通过。最终部署清单仍为 `bottle-grasp-deployed-20261004.json`；冻结清单中除获授权抓取模块以外的其他 22 文件全部一致，包括追踪、串口、运动学、运动模块及配置。

实机只读证据：`debug_logs/grasp-coordinate-audit-20261004-155836/` 与修复后 `grasp-coordinate-audit-20261004-160503/` 各 8 轮、48 条 PRAD，外层拒绝所有非 PRAD 字节，没有运动。修复后 8 轮采样像素与投影像素全部一致，中心深度中位数 0.369 m，目标坐标中位数 `[0.357719768,0.004839370,0.016611951] m`，最大两两差 2.596 mm。旧预抓取可规划；完整旧接近在第 10 点（30 mm 余量、0°）超过原单步 PWM 限制，未执行该轨迹。此前不同摆放得到的可达范围只适用于相应高度与当时模型，不能作为任意瓶子高度的通用范围。

第一次真实动作：`debug_logs/grasp-authorised-pregrasp-20261004-160758/`。工程外受限测试入口 `restore_backups/grasp-authorised-pregrasp-20261004.py` 禁止额外居中，只重新获取两组新 RGB-D/完整 PRAD，预检通过后最多允许一包 5000 ms 的 OBSERVABLE_PREGRASP；底层 write 只放行 PRAD 及该唯一精确数据包。发送 PWM `[1513,1214,2464,1706,1500,1112]`，到达回读 `[1513,1212,2464,1706,1500,1112]`，原回读门通过。该运行共 42 条 PRAD、1 个运动包，0 个接近、闭爪、抬升或 PDST 包。按现有 FK 算出的 TCP 至锁定抓取点间距 0.110467 m，仅是模型估计，不是尺测间距。

当前明确阻塞：动作完成后 RGB 无法稳定重识别，结果为 STOPPED / `target did not become RGB-stable`，保持预抓取姿态。实拍显示相机主要朝向桌面，瓶子仅有底部在画面顶端；但现有模型将锁定抓取参考点投影到约 `(379,111)`、相机 Z 0.1548 m，预测在 640×480 画面内。模型与实拍不一致，尚不能把原因单独归为相机外参、PWM/实际关节角映射、目标补偿或瓶子是否被移动；不能仅因 calibration 标志为 true 就认为绝对几何已验证。截图、wire_audit、summary、`post_pregrasp_fov_check.json` 均保留。安全闭合 PWM 仍为“未测”，2000 候选及闭爪保护未改。

下一步最值得恢复：保持当前姿态，以现场夹爪与瓶子的实际高度/间距核对当前运动学和相机投影，再决定是否局部修复预抓取的可观测姿态；未经核对不继续旧接近。几何验证后再测安全闭合 PWM，随后另获现场授权逐段验证接近和夹持。本轮不能宣称已完成自动抓取。

现场反馈补充：用户明确报告夹爪比瓶子中心低约 10 cm、前后间距约 10 cm，并提供侧视图；照片确认夹爪与相机朝桌面且低于瓶身。间距是现场估计，尚无尺测；前后余量大致符合 110 mm 规划，高度误差明显。配置中的旧三姿态验证实际是 Servo000 的 1440/1500/1560 三个底座角度，仅验证 yaw 变化下的静止瓶子重复性，没有覆盖此次俯仰及肩肘关节姿态变化，不能据此确认所有姿态的手眼/FK 几何准确。

根据该反馈仅在离线模型中预演目标高度加 80/100/120 mm，未应用到生产配置：80 mm 的原开爪轨迹通过；100/120 mm 仍在 94 mm 余量点超过原单步 PWM 限制。因此不能把粗略“低 10 cm”直接写成永久高度补偿并宣称流程恢复。证据 `provisional_height_correction_offline.json`。

下一项已准备为受控增量核对，而非自动抓取：复用原 `plan_lift`，从已回读姿态保持水平位置和俯仰，预计用 5000 ms 上抬 40 mm，PWM 候选 `[1513,1325,2331,1494,1500,1112]`；规划文件 `proposed_open_vertical_check_40mm.json`。不修改标定、不接近、不闭爪。此前单次预抓取授权已执行完，另请求现场授权后才可进行新动作；截至本段记录尚未发送此动作。

NoMachine 只读窗口已从当前预抓取姿态重新启动，PID 6110、目录 `debug_logs/bottle-grasp-20261004-161520/`，只查询完整六轴，不重新初始化，不执行任何姿态修正；Q/Esc 可退出。

## 31. 2026-10-04 已授权高度增量检查，修复抓取到位误判

用户另行明确授权一次预计上抬 40 mm、5000 ms、保持水平位置和俯仰的开爪检查。首次运行 `debug_logs/grasp-height-check-20261004-162452/` 在写入前发现 Servo001 从之前 1212 变为约 1200 PWM，超过受限诊断入口的 5 PWM 起点一致性阈值，6 条 PRAD、0 个运动包，未消耗单次动作授权。随后只读三组回读全部为 `[1513,1201,2464,1706,1500,1112]`，共 18 条 PRAD；这 11 PWM 差值在原 40 PWM 回读容差以内。保持同一个 5 PWM 起点检查，仅把诊断入口起点刷新为三组一致的实测姿态，重新规划从该当前姿态的同一 40 mm 增量，没有放宽运动范围或重放动作。

第二次运行 `debug_logs/grasp-height-check-20261004-162735/` 写入唯一 5000 ms 动作 `[1513,1316,2337,1497,1500,1112]`，原到位回读 `[1513,1295,2357,1497,1500,1112]`，再次查询为 `[1513,1295,2354,1497,1500,1112]`。总计 54 条 PRAD、1 个开爪上抬包，0 个接近、闭爪、PDST 包；此运行与上一预抓取是两次分别获得授权的真实动作。旧接口在每轴误差均不超过 40 PWM 时报告成功，但 FK 换算实际回读只上移 20.46 mm、水平偏移约 9.94 mm，未支持“已到达规划 40 mm 终点”的结论。该量仍是反馈模型估计，不能替代实际位移。用户之后回复“还差 6 cm”，与之前低约 10 cm 合起来提示现场上移约 4 cm，但两者都是粗略估计，尚未通过尺测确认；不能直接归因为欠压或某个舵机损坏。

已确认的软件漏检：抓取入口把宽松的逐轴 PWM 到位条件直接当作精确 TCP 到位，允许约 20 mm 位置偏差进入下一阶段。修复仅位于新 `tools/bottle_depth_grasp.py` 的 PreviewArm：旧串口操作结束后，若该次动作有 IK，则用完整回读、原 FK 与 TCP 对比量化目标。使用已有 `demo_grasp.near_final_tolerance_m`（5 mm）及 `closed_loop.final_tool_pitch_tolerance_deg`（2°）作为抓取专用到位门；不满足则返回失败并保持姿态，不重发、不补动作。该门不证明真实物理精度；其作用是拒绝反馈本身不能支持的成功结果。只在每次已发送动作结束后计算，不增加逐帧开销，旧追踪、串口 40 PWM 容差及磁盘配置不改。

`tests/test_bottle_depth_grasp.py` 增加实测回读回归：旧 40 PWM 条件通过而 TCP 约 20 mm 偏差时必须拒绝，且仅调用一次发送；模拟准确到位允许继续。原完整 mock 抓取和不闭爪接近流程继续保留。验证结果在最终部署后补录；候选源及真实测试记录不会通过重发来掩盖偏差。

当前仍比瓶子中心低约 6 cm，尚无新的运动授权，当前相机仍没有稳定 bottle。下一步需要尺测真实上抬量、核对 PRAD 与关节角映射及当前俯仰下的相机/TCP 几何。安全闭合 PWM 仍未测定；不直接把 6/10 cm 写入标定或尝试盲抓。只读窗口随后再次启动，日志 `restore_backups/grasp-after-height-readonly-20261004.log`，无需重新初始化。

最终验证：到位核验候选全套 174 项通过（2.948 秒），正式工程 174 项通过（2.779 秒），其中新抓取模块 22 项；全局禁止物理 serial.Serial。完整模拟旧抓取也改用新 PreviewArm，因此正向到位门与原规划/状态流程共同跑通，而非只测试孤立阈值。compileall、bash -n、硬件未打开的配置检查、Git diff --check 通过；关闭标定门仍为 false。新增抓取到位门在本轮两个已授权动作之后部署，没有为验证此门再发真实动作。

修改前补充备份：本地 `D:\Agent\restore-backups\grasp-arrival-check-before-20261004\`、板端六文件 `restore_backups/grasp-arrival-check-before-20261004.tar.gz` 及清单。最终候选 `grasp-arrival-candidate-20261004.zip`，测试日志 `grasp-arrival-tests-20261004.log`、`grasp-arrival-deployed-tests-20261004.log`。部署逐文件匹配备份摘要并保留权限，22 个冻结文件仍与最初追踪清单一致；六文件本地/板端按 LF 规范化后同步，部署清单更新为 `bottle-grasp-deployed-20261004.json`。

当前连续只读进程 PID 6724，目录 `debug_logs/bottle-grasp-20261004-163151/`，NoMachine 显示实时 OpenCV 图像；既有进程不热加载新源码，但其 observe_only 路径不会运动，抓取专用到位核验不影响该路径。已授权动作共两包：一次预抓取、一次高度检查；未接近、未闭爪、未抬起瓶子，未更改物理标定或永久高度补偿。停止在明确的姿态/反馈几何与闭爪端点阻塞处。

## 32. 2026-10-04 接入已完成追踪：先定位，再测距接近

用户要求利用此前自动追踪定位，然后利用距离伸近夹爪抓取。确认原新抓取入口仍调用旧 BottleGraspDemo._center，未复用已经调好的连续流式追踪。本轮只修改抓取衔接和说明，未执行真实追踪、初始化、接近、闭爪或抬升。此前两次单次动作授权已执行完。SSH 恢复后确认旧只读窗口已退出 130，16:48 未发现追踪或抓取进程，没有自动重启运动程序。

修改前保存本地六文件 `D:\Agent\restore-backups\grasp-track-handover-before-20261004\`，板端 `~/restore_backups/grasp-track-handover-before-20261004.tar.gz` 与 `grasp-track-handover-original-20261004.json`。板端六文件先核对上一部署 SHA-256，全都匹配。Git HEAD 仍为 35c762d4cdb8e2878dbd3745bb59530518827df0，保留已有未提交修改。原完整备份继续保留。

仅 `arm_grasp_pipeline/tools/bottle_depth_grasp.py` 增加抓取专用衔接类：直接复用原 LiveObservationSource、TargetTracker、run_visual_tracking、TrackingIO 和原运动接口，使用同一个 D435Source、RKNN 检测器与 960×520 可缩放 OpenCV 窗口。定位沿用 14 Hz 上限、60 PWM 单步、100 ms 插值、两倍修正增益和 RGB 目标关联；不修改原追踪实现。只在原控制器已确认反馈及图像有效、同一 track_id 连续两次进入 ±18 像素且无下一修正时退出定位；重复轮询不计作新观测，丢失、暂停、过期图像或目标变化重置累计。沿用旧抓取 45 秒定位超时，超时不能作为伸爪条件。定位期间关闭抓取串口预览泵，避免两套摄像读取/推理同时运行；图像由原追踪主循环连续显示。

定位结束先等待原 TrackingIO 收尾及最后目标 PRAD 核验成功，再记录有限的结束时间。以最后追踪框建立 RGBIdentityGuard，后续测距只读取这只瓶子的更新图像，不调用无身份约束的重新选瓶逻辑。测距图像必须晚于定位收尾与新六轴回读，连续 RGB 样本仍需在中心区域；随后沿用两组三维锁稳定性及整个所选旧开爪轨迹预检。目标丢失、歧义、离开中心或最终追踪回读失败均停止交接，不发送预抓取。预抓取后的重识别也沿用身份约束。

调用链现在为：run_bottle_grasp.sh → 新抓取入口 → 原连续视觉伺服 TRACK_LOCATE → IO 收尾 → 同瓶新 RGB-D/PRAD 的 FAR_DEPTH_LOCK → 原轨迹预检 → OBSERVABLE_PREGRASP → NEAR_HORIZONTAL_APPROACH →（仅完整模式且闭合标定通过）CLOSE_VERIFY_LIFT。旧 110 mm 预抓取、约 8 mm 分步接近、6 mm 门、最后插入和 15 mm 试抬升点位保持原样；抓取到位门、近场静止瓶子的保留坐标策略和安全闭合门保留。串口容差、settle、磁盘配置、手眼/TCP/关节标定均不改。observe_only 仍直接走只读路径，不启动定位控制器。

`tests/test_bottle_depth_grasp.py` 新增 9 项回归（共 31 项）：共享相机/检测器的完整模拟抓取及事件顺序、原流式控制实际输出修正后才交接、无深度时可 RGB 定位但不能接近、无瓶定位超时零运动、不能换瓶或使用定位前图像、交接离开中心拒绝、最后回读失败阻止交接、Q/操作停止不能转入抓取、重复轮询和丢失不能凑成稳定居中。测试相机与串口为模拟，不证明真实几何准确。全部测试全局禁止 physical serial.Serial；候选完整 183 项通过（3.593 秒），compileall、bash -n、无硬件配置读取、Git diff --check 通过，safe_close_ready 仍为 false。候选及日志为 `restore_backups/grasp-track-handover-candidate-20261004.zip`、`grasp-track-handover-all-tests-20261004.log`。

本轮修改文件：新抓取入口、其回归测试、指令合集第 8 项、本报告。bottle_demo.py 与 run_bottle_grasp.sh 本轮不改；指令合集第 4/7 项与原报告前缀逐字保留。完整模拟流程已支持先定位再抓取，不能据此宣称真实自动抓取成功。现场夹爪仍低约 6 cm，当前姿态下 FK/相机投影与实拍不一致；安全闭合 PWM 仍未测，2000 不开放真实闭爪。下一步先核对实际高度/关节反馈和相机安装几何，再测安全闭合点；新的真实动作需要另行确认现场安全。正式部署和冻结文件核对结果在完成后追加。

正式部署完成：写入前六文件再次匹配本轮备份摘要，候选 Python 与已测试隔离副本一致，只替换实际变化的四文件并保留权限。22 个冻结文件全部匹配最初追踪清单，原第 4/7 项未改。正式工程完整 183 项通过（3.660 秒），全局禁止物理 serial.Serial；compileall、bash -n、无硬件配置检查通过，安全闭合门仍为 false。本地/板端六文件按 LF 规范化同步，部署清单仍为 `restore_backups/bottle-grasp-deployed-20261004.json`，正式日志 `grasp-track-handover-deployed-tests-20261004.log`。未为此次衔接验证启动任何真实运动程序；现场高度与夹持测量仍待完成。

## 33. 2026-10-04 掉电后继续：恢复回读，拒绝截断瓶身的三维坐标

用户报告机械爪刚才没电并要求继续。重新 SSH 到 10.78.139.224，18:49 香橙派已运行约 3 小时 24 分钟，D435 和 CH340 均在线；六部署文件与清单匹配，22 冻结文件一致，第 32 节更新在中断前已完整保存。随后发现用户新启动的追踪 PID 9170（track-window-20261004-184947）占用相机和串口，检查原退出路径不发送 PDST 后用 SIGINT 正常退出，最后 TRACK_STREAM_FINAL 回读通过并保持姿态。未启动新的真实运动流程。第一次独立查询入口缺少包父目录而发生 import 错误，未连接串口；补充诊断进程 sys.path 后继续，不修改工程路径配置。

独立三轮六轴 PRAD 为 `[1516,1907,1968,737,1500,1112]`，Servo001 小幅在 1906～1908 之间，其他值一致，含此前担心的 4/5 号全部有效；18 条查询、0 个运动包。随后复用新入口 observe_only 做六轮 RGB-D/YOLO/PRAD，外层 Serial.write 只放行精确 `#00[0-5]PRAD!`，36 条查询、0 个运动包，退出 0，NoMachine 的 OpenCV 窗口正常。总共本轮独立诊断 54 条状态查询，无初始化、接近、闭爪、抬升或 PDST。证据 `debug_logs/grasp-after-power-20261004-185228/serial_readonly.json` 和 `camera-view/{events.jsonl,wire_audit.json,after_power_summary.json,reference_point_audit.json,latest_debug.jpg}`，终端日志 `restore_backups/grasp-after-power-readonly-20261004.log`。实拍显示 YOLO 9.9 FPS、NPU 32.3 ms，仅为该截图时间窗。

用户现场重新量到夹爪中心比瓶身中心高约 13 cm、夹指至瓶身表面前后约 15 cm。当前姿态已不同于上次高度检查，不沿用“还低 6 cm”。六轮原始相机深度 0.213～0.214 m；原模型到补偿抓取参考点距离中位数约 0.175596 m，目标重复性最大两两差 1.375 mm。扣除旧 40 mm 高度补偿后，模型估计闭爪 TCP 比目标中心高约 69 mm、未标定开爪 TCP 高约 78 mm。夹爪参考点、补偿抓取点和实际瓶身中心定义不同，这些数不能直接互换，稳定性也不代表绝对准确。不能把现场 13 cm 简单写成新的永久补偿或据此断言欠压/舵机损坏。

确认新的软件坏点：六个 bottle 框均为 y1=160～161、y2=477～478，图像高 480；下载实拍核验瓶底和下半身被图像底边截断。原代码仍把截断框中心当作瓶身中心，生成 valid_depth_lock 并用于规划，即使深度本身稳定也不能支持该三维目标。使用原数据仅离线预演：旧 110 mm/40°预抓取有解，完整开爪接近在第 5 点（70 mm 余量、25°）无 TCP IK 解，未执行；该结果还依赖被截断的目标，不作为移动或放宽限位的理由。

最小修复：BottleDemoVision 增加可选 require_complete_bbox，默认 false 保持旧入口行为；新 tools/bottle_depth_grasp.py 启用。检测框距任一图像边缘不超过 5 像素时，保留 RGB 框、身份关联及原始深度统计，但标记深度不可用于抓取，reason 为 partial bottle，observer 收到相同无效结果。5 像素用于覆盖实际 477/478 边缘及检测框舍入误差，不是新的机械限位。远处锁因此拒绝；近场已有有效远处锁时沿用原 RGB 身份检查和保留坐标策略，不从截断框更新高度。预览直接显示深度失效原因。原追踪控制、串口、标定、TCP、点位和磁盘配置均不改，也未增加推理次数、逐帧存图或工作线程。

修改前保存本地 `D:\Agent\restore-backups\grasp-partial-bottle-before-20261004\`、板端六文件 `restore_backups/grasp-partial-bottle-before-20261004.tar.gz` 和原摘要清单。修改五文件：bottle_demo.py、新抓取入口、其测试、指令合集第 8 项、本报告；第 4/7 项保持原文。新增 4 项回归：截断框即使有可信深度也不能建立抓取坐标，近场保持 RGB 身份但不刷新三维点，完整瓶子保留有效测距，旧默认行为不变；完整共享相机 mock 流程同时启用该检查。候选完整 187 项通过（3.686 秒），全局禁止 physical serial.Serial，compileall 通过。候选和日志为 `grasp-partial-bottle-candidate-20261004.zip`、`grasp-partial-bottle-tests-20261004.log`；正式部署和实机只读复核在完成后追加。

下一步先让瓶子完整进入图像并重新只读测距、预演轨迹；不根据当前截断框数据直接运动。几何误差仍需完整目标和实际高度/距离核对后判断；安全闭合 PWM 仍“未测”，真实闭爪继续拒绝。此前两次单次动作授权已消耗，本轮未请求或执行新的真实动作。

正式验证与部署完成：五个变化文件逐一核对原摘要后替换并保留权限，187 项正式测试通过（3.887 秒），compileall、bash -n、无硬件配置检查通过；22 冻结文件与第 4/7 项不变。正式日志 `restore_backups/grasp-partial-bottle-deployed-tests-20261004.log`。修复后的六轮实机只读复核 `debug_logs/grasp-partial-readonly-20261004-191455/` 为 36 条 PRAD、6 次 partial bottle 拒绝、0 个 valid_depth_lock、0 个运动包，退出 0；与修复前相同的截断物体不再生成三维抓取目标。

随后开启持续只读 NoMachine 窗口，当前 PID 10374、目录 `debug_logs/grasp-partial-readonly-20261004-191823/`，日志 `restore_backups/grasp-partial-bottle-live-owner-20261004.log`。工程外入口 `restore_backups/bottle_depth_grasp.py-readonly-20261004.py` 的底层写入白名单仅允许 PRAD，审计使用有界计数并每秒更新，退出保持姿态；该名字能被已有启动脚本的设备占用检查识别，未改冻结启动脚本。Q/Esc 可退出，再运行第 4/8 项。当前仍没有有效完整瓶身锁，已请求用户保持机械臂不动、把瓶子沿桌面远离底座约 10 cm 直到完整入镜；收到新完整图像后再测距/预演，仍不自动授权新的真实动作。

## 34. 2026-10-04 完整入镜后的重新定位与演示预检

用户确认瓶子已完整出现在屏幕，要求开始定位并演示抓取。旧 SSH 会话已失效，重新连接 10.78.139.224 成功。19:31 确认只读窗口 PID 10374 仍正常显示并独占串口，相机最新图像不足 1 秒；六部署文件及 22 冻结文件摘要全部一致。未重启追踪或发送运动包。

本次重新测距获得有效 bottle 锁，相机原始深度 0.323～0.324 m，六轴回读约 `[1516,1907,1968,737,1500,1112]`。29 个近期锁的补偿抓取坐标中位数约 `[0.34539,0.01714,0.10249]` m；12 秒内最大两两坐标差约 21.3 mm，主要可见检测框下边缘波动。程序的完整边界检查已通过，但检测框中心与实际瓶身夹持中心、既有运动学/手眼/TCP 的绝对误差仍不能由这些重复测量证明。下载实拍至本地 `restore-backups/grasp-full-bottle-locate-20261004.jpg`，NoMachine OpenCV 显示保持，未添加浏览器。

以三组新的完整检测锁分别对原 110 mm/40°预抓取及完整开爪接近轨迹进行离线检查，全部通过原 IK、PWM 限位、步长和末段水平约束。首点候选 PWM 为 `[1523,1417,2122,1242,1500,1112]`、`[1523,1417,2124,1243,1500,1112]`、`[1523,1423,2182,1285,1500,1112]`，持续 5000 ms，仅为定位前预演，不能作为随后真实动作的固定点位。规划进程全局禁止打开物理 serial.Serial，并禁止调用 execute_assignments；首次辅助脚本导入了不存在的 depth_alignment 模块，导入阶段退出且未接触硬件，改为实际 target_depth.BBox 后完成检查。证据保存在只读运行目录的 `locate-request-20261004.json` 和 `locate-preflight-20261004.json`。

可执行演示已准备为现有抓取入口的 `--max_stage pregrasp --dry_run false --enable_arm`：先复用原连续视觉追踪定位，等待最终回读，再对同一瓶子获取新的稳定深度与六轴状态，重新预检后仅执行一次 5 秒开爪预抓取，随后停止核对现场高度/间距。不自动初始化，不进入后续伸近、闭爪或抬升。当前安全闭合 PWM 仍未测定，真实闭爪保持禁用。已按用户既定安全要求请求本次路径/线缆、空爪打开及现场急停确认，收到确认前持续保持只读。19:36 审计累计 14473 条 PRAD、0 个运动包；这是该持续窗口的累计数，不是本次新增数。本轮不修改业务代码、配置、标定或指令合集第 4/7 项。

用户随后明确确认现场安全并允许一次定位及开爪预抓取。退出旧只读窗口时最终累计 16896 条 PRAD、0 运动。工程外审计入口首先两次误拦了原运动接口自动附加的 Servo004=1500 保持项，各有 12 条 PRAD、0 运动；查明实际线上包为 000/003 与固定 004、100 ms 后，仅修复工程外审计白名单，离线验证固定 004 可通过、改变 004 或闭爪仍拒绝，未改生产运动接口或扩大动作授权。

19:41:27 的正式单次动作目录为 `debug_logs/authorized-pregrasp-20261004-194127/`。定位约 3 秒完成，同一 track_id=1 连续两次居中，最后追踪回读通过。两组新深度 0.323/0.321 m，抓取参考点两两差 2.019 mm；预抓取重新计算为 `[1521,1429,2134,1240,1500,1112]`，发送一次 5000 ms，实际回读 `[1521,1414,2134,1225,1500,1112]`。旧每轴 40 PWM 容差本会放行，新抓取专用 FK 到位检查发现 15.1 mm/4.4°超出 5 mm/2°，按预期停止，不重发、不继续接近、闭爪或抬升。该次底层审计为 114 条 PRAD 写入尝试、11 个追踪包及 1 个开爪预抓取包；没有 PDST 或闭爪。完整证据在 events.jsonl、summary.json、wire_audit.json，控制台 `restore_backups/grasp-authorized-pregrasp-wrist-hold-20261004.log`。

动作后重新开启持续只读 NoMachine 窗口 PID 11417、目录 `debug_logs/grasp-partial-readonly-20261004-194240/`，全部底层写入仍只允许 PRAD。静止后 Servo001 在约 1418～1420、Servo003 在 1225/1240 之间变化；不能从单次到位失败直接认定供电不足、舵机损坏或软件缓冲错误。下载截图 `restore-backups/grasp-after-pregrasp-20261004.jpg` 确认瓶子上半身在图像顶部之外，剩余瓶身被识别为 cup。用户实测夹爪比瓶身中心高约 3 cm、夹指前后还隔约 15 cm，并指出相机朝下、希望抬头约 45°且完成完整抓取。这替代此前高 13 cm 的姿态记录，但不是新的闭合 PWM 测量。

保留实际位置离线检查：当前姿态下原地保持 TCP 或下降 30 mm 后转到旧工具 pitch=0°均无 TCP IK 解；旧目标的 110 mm 余量直接转到 pitch=0°也无解。没有简单增加 Servo003 的固定角度，没有改限位或标定。原可达接近轨迹会配合伸近将工具 pitch 从 40°逐步变成 0°；当前模型下相机俯仰从约 -29°变到 +11°，这不证明实际相机水平或高度准确。证据 `post-pregrasp-camera-geometry.json`、`fixed-tcp-level-preflight.json`。第一次固定 TCP 辅助计算将预抓取余量设为 0 而被接口拒绝，改用同一 TCP 加 110 mm 虚拟目标、再扣回同样余量后才记录真实 IK 无解；全部计算禁止物理 serial.Serial。

## 35. 2026-10-04 抓取近场目标保持的最小修复

确认新的抓取入口把旧配置的 bottle/cup 别名强制收窄为 bottle，即使已锁定的同一瓶子在近场被识别为 cup 也会丢失。同时运动预览使用临时身份 guard 更新画面，定位交接的 guard 停留在运动前的小框；一次长预抓取后重新取图易因目标面积变大而拒绝。前一轮真实动作先被 TCP 到位门阻止，本项修复的是随后必然遇到的视觉衔接问题，不宣称修复了机械到位或绝对几何误差。

只改新 `tools/bottle_depth_grasp.py`：远处定位和测距继续仅允许 bottle；有效远处锁建立并开始预抓取后，才对这一已有身份开放旧 cup 别名。串口工作线程等待运动时的主线程预览直接更新同一个交接 guard；重新识别与后续接近继续使用这一身份。保留原位置/大小连续性、歧义拒绝、截断框不刷新三维点和全部到位/闭合检查；不从画面中新选一个 cup，不增加 YOLO 推理次数或工作线程。旧追踪、串口、点位、40 mm 高度补偿、手眼/TCP/关节标定全部不改。

`tests/test_bottle_depth_grasp.py` 新增 3 项有意义的回归：原完整 mock 路径在预抓取后同瓶变为 cup 仍能接近、闭爪和试抬升；远处 cup 不能替换已定位的 bottle 或触发预抓取；连续预览允许相邻框逐渐变大但拒绝跳到另一个 cup，证明运动前旧小框会被错误拒绝。候选及正式完整 190 项均通过（4.512/4.448 秒），所有测试全局禁止物理 serial.Serial。compileall、无硬件配置读取通过，safe_close_ready 仍 false；模拟完整流程不证明真实抓取成功。

修改前本地四文件保存于 `restore-backups/grasp-near-continuity-before-20261004/`，板端六文件完整增量备份为 `restore_backups/grasp-near-continuity-before-20261004-195341.tar.gz` 及摘要清单。候选在工程外 `grasp-near-continuity-staging-20261004/rk3588_ai/` 验证，部署前再次核对六源文件摘要，保留权限后只替换实际变化文件。部署后 22 冻结文件全部一致；指令合集第 4/7 项保持原文，第 8 项说明近场身份保持、完整抓取入口，并用最新实测替换过时现场摘要。日志为 `grasp-near-continuity-tests-20261004.log` 和 `grasp-near-continuity-deployed-tests-20261004.log`。

当前已实机完成定位和一次开爪预抓取，已软件修复近场视觉交接并验证完整 mock 抓取。真实完整抓取尚未完成：到位回读超差仍存在，现场高度/相机安装几何需继续核对，安全闭合 PWM 仍未测。停止原因是状态与安全检查失败，不是几秒总时长上限；一旦这些条件通过，现有 lift 模式按完整阶段运行一次。单次定位/预抓取授权已执行完，后续真实调整、闭爪测量、接近或抬升需要新的现场确认，不能直接把 2000 候选改成“已标定”。

## 36. 2026-10-04 恢复观察姿态、追踪定位和首次夹爪测试

用户明确确认现场安全并授权一次恢复、定位及首个闭爪测定动作。停止原只读进程后，工程外受限诊断入口仅允许六轴 PRAD、指定的一次初始化、定位期间 000/003（附带固定 004）以及指定的一次 005 测试。真实恢复目标 `[1500,1909,1968,620,1500,1112]`、5000 ms；回读 `[1500,1910,1983,620,1500,1112]`，符合旧 40 PWM 条件。原追踪完成定位，共 18 个追踪包，终点 `[1518,1911,1983,731,1500,1112]`，同一瓶子两次对齐交接。随后两次只读完整瓶子测距为 282/284 mm。一次夹爪测试由 1112 到 1132、1000 ms，回读成功；没有把这一步声明为瓶子闭合点，也没有修改标定。

用户随后要求最大张开再夹紧，明确接受瓶子受压。按该授权已单次恢复旧最大张开值 1112、1000 ms，其他臂关节不改变，004 保持 1500；实际回读 `[1518,1910,1983,731,1500,1112]`。该次只有 `{#004P1500T1000!#005P1112T1000!}` 一个运动包。证据目录 `debug_logs/locate-calibrate-20261004-201727/` 包含定位日志、测距、`wire_audit.json`、`max-open.json`。此前授权序列合计 9702 条 PRAD、1 个恢复包、18 个定位包、1 个 20 PWM 夹爪测试包；最大张开另为 1 包。未接近瓶子、未试夹 2000、未抬升。

离线完整预检发现第一次新瓶子坐标约 `(0.300,0.001,0.100) m`，旧 86 mm 余量/30°点需要 003 改变 123 PWM，超过既有 120；即使分段，此后 70 mm/25°点仍无限位内 IK，不能仅取消单步限制来恢复。当前模型相同高度下，扫描的原轨迹前向距离 335～371 mm 可通过；这是有限区间扫描，并非机械臂全部工作空间或实物尺测结果。没有修改轨迹、限位、标定。证据 `profile-deltas.json`、`profile-workspace-scan.json`。

用户把瓶子再向外移动后，实时图像中 bottle 可完整识别，但 30 个只读锁的深度在 304～328 mm，换算点前向 309～339 mm、高度 55～113 mm；005 始终 1112，003 回读出现 716/731，002 出现 1968/1983，瓶子框底边也明显跳变。部分旧轨迹仍在降俯仰时超过 PWM 限制或无 IK，不能选择偶然通过的一帧就当作整段可靠抓取。瓶子框变化、深度与 PRAD 各自贡献尚未完全分离，不能归因为电源不足、CPU/NPU 性能不足或某个电机已损坏。只读 NoMachine 窗口 PID 13627，目录 `debug_logs/grasp-partial-readonly-20261004-203613/`；底层仅 PRAD，禁止所有运动写入。新位置证据 `repositioned-preflight.json`、`repositioned-depth-stability.json`，本地调试图 `restore-backups/grasp-repositioned-20261004.jpg`。

## 37. 2026-10-04 完整夹取后保持，允许明确的单次候选试夹

根据用户“最大打开再夹紧瓶身、允许瓶子受压”的要求，只在原抓取流程增加 `close` 结束阶段：原追踪、测距、预抓取、接近、最后 6 mm 插入、旧闭爪候选，随后保持，不进入试抬升。新入口 `--max_stage close --test_close_pwm 2000 --dry_run false --enable_arm` 显式选择一次未经标定的旧候选试夹。候选必须与 grasp/demo 配置一致且在既有 005 限位内；该参数不能用于 lift 或 observe_only，不写标定标志。普通 close/lift 仍要求原闭合标定，既有真实运动授权和现场安全确认要求继续适用。

修复伸爪前预检遗漏：close/lift 除原 13 段接近外，提前检查最后 6 mm 插入的 IK、限位和单步 PWM；失败在第一次预抓取前停止。新抓取入口的远处测距由两帧改为五帧，保留原 15 mm 坐标一致性阈值，减少偶然两帧误当稳定锁的机会；这不修复绝对标定，也不声称已消除观测抖动。只增加一次动作前检查，不增加逐帧推理次数、线程或框架。错误日志记录实际 PWM 步幅及配置限值。

修改文件：`arm_grasp_pipeline/bottle_demo.py`（close 保持阶段、受限候选试夹和最终插入预检）；`tools/bottle_depth_grasp.py`（参数及五帧锁）；`tests/test_bottle_depth_grasp.py`（完整模拟夹取不抬升、候选范围和标定不变、禁止试夹抬升/只读、最终插入失败前不运动）；`指令合集.md`（第 8 项新入口及实际含义，4/7 原文保留）；本报告。`run_bottle_tracking.sh` 及旧追踪、串口、模型、标定文件不改。修改前本地六文件备份 `restore-backups/grasp-close-hold-before-20261004/`，板端 `restore_backups/grasp-close-hold-before-20261004-204847.tar.gz` 与原 SHA 清单，保留所有未提交修改。

验证与部署：工程外候选完整 194 项测试通过（4.533 秒），全局禁止物理 serial.Serial；compileall、bash -n、新 close 入口的无硬件配置检查通过。部署前逐一核对六个原文件 SHA，仅替换实际变化的五文件，保留权限；正式工程配置检查通过，硬件未打开，safe_close_ready 仍 false，试夹日志明确 calibration_changed=false/lift_allowed=false。22 个冻结文件部署前后完全一致，原追踪脚本不改。完整真实试夹尚未执行；已准备工程外一次性串口白名单入口，只允许 PRAD、原定位、一次开爪预抓取、最多 14 个开爪接近/插入包和末尾一次 2000 试夹，不允许初始化、PDST、抬升或闭爪后再移动。按用户最初安全约定，等待本次整段伸爪和闭合的现场确认。

## 38. 2026-10-04 已授权完整试夹的结果与交接修复

用户另行明确确认现场安全，授权一次先追踪、五帧测距、原预抓取和分步接近、最后试夹到 2000 并保持的完整流程。实际运行目录 `debug_logs/grasp-close-trial-20261004-205924/`，39 个 000/003 追踪包、426 条 PRAD，约 20 秒达到定位交接，最后回读 `[1503,1910,1983,740,1500,1112]`。交接框 `(274,4,393,456)` 随后的新框偏离 ±18 像素条件，报 `tracked bottle moved out of alignment before depth lock`。预抓取、接近、闭爪均为 0 包，未抬升、不重发、不初始化、不发送 PDST；本次实际没有夹住瓶子。日志及白名单审计保留全部运动包，而不是根据 summary 猜测是否动作。

确认抓取衔接会在同一身份的一帧框偏移后立即退出。最小修复仅位于新抓取入口 `_snapshot_then_initial_sample`：远处交接时保持机械臂，最多等待 12 帧，必须连续两帧同瓶进入既有中心条件；每次重新获取完整 PRAD，并使图像晚于新回读。偏移时只记录框和像素误差，不发送修正或伸爪；持续偏移、目标切换/歧义、无有效深度仍停止。不会无限等待、自动重新初始化或重复本次真实动作。增加瞬时偏移后恢复的回归，并将持续偏移用例验证为 12 次后失败。首次候选测试只有新增测试夹具的 capture/arrival 时间不一致，修正夹具后完整 195 项通过（4.791 秒），物理串口全局禁止。两源文件部署 SHA 与本地按 LF 规范化完全一致，22 冻结文件再次确认不变；后续只把预览和距离日志明确标为 estimated TCP / gap_is_estimate，无动作逻辑变化。备份 `restore_backups/grasp-handover-wait-before-20261004-210347.tar.gz`、本地 `restore-backups/grasp-handover-wait-before-20261004/`，日志 `grasp-handover-wait-tests-20261004.log`。

额外只读串口诊断发送 40 个 PRAD、0 个运动，原始回包明确交替出现 002=1968/1983、003=725/740；120 ms 尾部采集未发现同一回复内两个矛盾值，因此没有证据认定串口解析错误或两个控制器重复响应。证据 `raw-prad.json`。随后相机背景核对 24 组同步六轴查询/新图，共 144 条 PRAD、0 个运动；排除启动第一秒或不足 90 个背景匹配特征的 7 组后，17 组有效，其中 12 组存在 PWM 跳变，背景特征位移中位幅度只为 0.053～0.150 像素。启动初期存在明显匹配异常，完整原始记录也保留，没有把这些异常当作机械臂确实运动。证据 `prad-camera-static-check.json` 与 `prad-camera-static-summary.json`。

结论限于这段只读观测：15 PWM 跳变不能直接证明相应物理关节位移；把瞬时 PRAD 直接送入 FK 会引入明显的姿态/抓取坐标估计波动。历史文档 `docs/VERIFY/C-5.2.5_arm_joint_mapping_real_grasp.md` 也提醒 PRAD 不能单独证明物理到位，但不能据此认定当前所有舵机都没有真实反馈。未证明具体回读来源、供电不足、电机损坏或绝对运动学标定正确；没有使用发出过的目标值冒充实测，也没有取消硬限位或精度检查来强行闭爪。完整自动夹取仍待可靠的抓取姿态估计与现场几何核对，闭合 2000 仍是试验候选而非实测完成点。

当前 NoMachine 只读窗口已恢复（PID 15382），仅查询和显示，不再自动动作。原本已完成的持续视觉追踪保持不变。下一步最值得恢复的是抓取专用的稳定姿态/测距估计，再用已授权范围另行准备可核对的真实接近；应先辨明反馈噪声与真实位移，不能反复移动瓶子或选择偶然通过的观测来掩盖问题。

## 39. 2026-10-04 再次请求抓取演示，完成只读准备

用户再次要求演示抓取。SSH 会话恢复正常，当前仅只读窗口 PID 15382 占用已知 `/dev/ttyUSB0`，夹爪回读为 1112；六个部署文件与摘要一致，22 个冻结文件未变化，没有重跑无变化源码的全套测试。使用最新 12 个只读目标锁、原 IK/限位和新增最后插入预检进行离线 close 规划，其中 5 个通过，其他观测在转姿处无 IK；最近三个失败点的目标高度约 58～74 mm，说明仍不能假定当前坐标稳定。证据 `debug_logs/grasp-demo-preflight-20261004-212638.json`，全部计算禁止物理 serial.Serial，0 个运动。

已检查工程外一次性真实抓取入口及正式 close 模式的无硬件配置读取。计划仍为当前姿态追踪、稳定测距和完整预检、原预抓取/分步接近/最后插入、一次 2000 候选试夹并保持；不初始化、不抬升、不修改标定。已按用户最初的真实动作先确认现场安全要求发出本次范围确认，尚未收到本次确认，因此没有暂停只读窗口或开始新的真实追踪/抓取。上一轮单次试夹已停止，不把重复请求当作现场状态已被重新核实。

## 40. 2026-10-05 重启后的新现场核对与实际定位

按交接书继续恢复，保留原追踪及未提交修改。10:21 板端已重启，D435 位于 USB 3 总线，CH340 与 `/dev/ttyUSB0` 存在，相机/串口无占用。六个部署文件与摘要一致，22 个冻结文件全部一致。普通配置检查与真实 close/2000 候选的 `--check_config` 均通过，`hardware_opened=false`，`safe_close_ready=false`，未修改标定。当前正式板端源码的 43 项抓取相关 mock 测试通过，0 failures/0 errors，全局禁止物理 `serial.Serial`；日志 `restore_backups/grasp-mock-current-20261005.log`。本轮未修改动作源码、配置或纯追踪功能。

首次六轮只读观测发出 36 条 PRAD、0 个运动包，回读约 `[1500,1496～1497,1500,1500,1500,1500]`，图像朝向天花板，无瓶子。目录 `debug_logs/grasp-partial-readonly-20261005-102237/`。用户随后明确确认现场安全，授权一次 5 秒恢复观察姿态及定位，暂不伸近/闭爪/抬升。恢复执行前完整回读已变为 `[1500,1906,1968,620,1500,1112]`，起始姿态检查中止恢复，因此代理发送的恢复运动为 0 包，变化原因未调查；证据 `debug_logs/authorized-observation-pose-20261005-102713/wire_audit.json`。

从新姿态复用原追踪执行一次真实定位，底层写白名单只允许 PRAD 和原 000/003、固定 004=1500 的 100 ms 追踪包。结果 `CENTER_READY`，16 个追踪包、144 条 PRAD，预抓取/闭爪/抬升均 0；日志 `restore_backups/grasp-locate-20261005.log` 及 `debug_logs/authorized-track-locate-20261005-102747/`（以日志内实际目录为准）。退出保持姿态，无 PDST。

定位后 12 次新只读观测均得到有效瓶子锁，72 条 PRAD、0 个运动包，目录 `debug_logs/grasp-partial-readonly-20261005-102821/`。回读约 `[1438,1905～1908,1968,745,1500,1112]`，相机深度约 0.335 m；目标范围 x=0.348～0.352 m、y=-0.0685～-0.0672 m、z=0.0878～0.1080 m。12 份原完整 close 路径全部通过离线预检，含预抓取、13 段接近与末尾插入共 15 个点。计算禁止物理串口，证据 `debug_logs/grasp-current-preflight-20261005.json`，本地副本 `D:\Agent\restore-backups\grasp-resume-20261005\`。

12 次观测中一帧检测框底边从约 396 扩至 463 px，造成约 20 mm 的目标高度变化，总坐标散布 20.435 mm，不能宣称这 12 帧整体达到 15 mm 稳定条件。正式动作仍必须重新采集连续五帧并通过原稳定锁与完整预检，不挑历史偶然帧，不放宽限位或 5 mm / 2° 到位核验。已提出本轮完整夹持范围的现场确认：新定位/五帧测距、1112 开爪保持、原 110 mm/40°/5 秒预抓取、分步接近至水平、最后 6 mm 插入、一次 2000 候选闭爪保持，不抬升，失败不自动重复。本段记录到现场确认前；后续执行结果见第 41 节。

## 41. 2026-10-05 实机预抓取停止、到位诊断及抓取专用时长修复

用户明确确认现场安全并授权一次完整 close/2000 保持，不抬升。运行 `debug_logs/grasp-close-trial-20261005-103301/` 重新取得五帧瓶子锁，坐标散布 2.7379 mm，原完整路径预检通过。实际只发送一次预抓取：`[1412,1388,2056,1214,1500,1112]`，六轴均 5000 ms；最终完整 PRAD 为 `[1437,1379,2056,1214,1500,1112]`。抓取专用核验报 14.2 mm / 3.3° 偏差而停止。底层审计共 66 条 PRAD、1 个预抓取包，追踪、接近、闭爪、抬升均为 0；未重发、未初始化、未发送 PDST。终端日志 `restore_backups/grasp-close-authorized-20261005.log`。随后 16 组完整查询仍有 000=1437～1438、001=1379～1380，不支持“再等一下就到位”；证据 `debug_logs/grasp-post-pregrasp-prad-20261005.json`。

用户现场报告夹爪完全张开，距桌面约 15 cm，距瓶身水平约 13 cm，正对瓶身。后续只读相机将近场同瓶识别为 cup，无法建立新的初始 bottle 锁；没有拿旧远处距离或局部瓶身伪造新三维测量。现场距离均为估计，不用于写入永久高度补偿或标定。

随后分别获得两次明确的小幅诊断授权：

- `debug_logs/grasp-arrival-probe-20261005-105523/`：000 从约 1438 到 1412，400 ms，回读确实到 1412；随后仅一次 001 到 1388，100 ms，回读仍 1379，诊断停止。18 条 PRAD、2 个小步运动包，夹爪保持 1112，未接近、未闭爪、未抬升。后续 6 组查询亦一致。修正 yaw 后，当前模型仍有约 5.45 mm 偏差，不能放宽 5 mm 门限放行。
- `debug_logs/grasp-shoulder-probe-20261005-110543/`：从新完整回读，只发一次 `{#001P1397T0300!#004P1500T0300!}`，夹爪保持张开，其余轴保持，48 条 PRAD。001 回读仍约 1377～1379。原串口接口的 `ok=true` 只说明落在既有 40 PWM 容差内，不等于确实到 1397。用户随后明确确认夹爪实际升高约 1 cm。物理动作与 PRAD 不对应，因此当前 001 的 PRAD 不能单独支持实际姿态核验；不把发出的 1397 冒充实测，也不据此继续接近。

可证明的独立软件修复仅在新抓取入口：增加 `GraspSerialAdapter`，保留原预抓取五秒动作，仅当最新完整六轴 PRAD 不超过一秒、000 变化在 1～60 PWM 时，将该轴的预抓取时长限制为 100～400 ms，其余五轴仍 5000 ms。26 PWM / 5000 ms 曾回读不足，单次 400 ms 诊断回读到位；这一修复由该对比支持，不代表已证明当前固件内部原因。缺少新完整状态直接拒绝该预抓取。原连续追踪、600 ms 接近、1800 ms 闭爪、硬限位、TCP/手眼、5 mm / 2° 核验及配置均未更改；没有新增逐帧计算、日志或线程。

旧资料描述过小增量/长时长的整数截断，以及 PRAD 并非物理编码器的可能性；当前控制器源码还有 UART5 原样转发 PRAD 的路径。尚未核实现场烧录版本及 001 的实际反馈来源，不能仅凭旧源码宣布固件根因，也没有证据证明供电或电机损坏。

修改前板端六文件备份及 SHA 清单为 `restore_backups/grasp-yaw-duration-before-20261005-110443.tar.gz` / 对应 JSON；本地备份在 `D:\Agent\restore-backups\grasp-resume-20261005\yaw-duration-before\`。隔离工程 `restore_backups/grasp-yaw-duration-staging-20261005/rk3588_ai/arm_grasp_pipeline` 完整 199 项测试通过，0 failures/0 errors，全局禁止打开物理 `serial.Serial`；日志 `restore_backups/grasp-yaw-duration-tests-20261005.log`。新增四项覆盖混合时长、其他阶段保持原包、缺少/过期/不完整回读拒绝、已修正 yaw 仍不能掩盖肩轴 5.4 mm 偏差及禁止重发。隔离入口 close/2000 的配置检查通过，`hardware_opened=false`、`safe_close_ready=false`。

工程外新审计候选 `restore_backups/bottle_depth_grasp_audit_20261005.py` 支持一次混合时长预抓取，其余仍限制为最多 14 次开爪接近/插入、前序完成后一次 2000 闭爪、闭爪后只读；不允许初始化、PDST、抬升或重复预抓取。默认运行不打开硬件；`--self_test` 只验证数据包，`--execute_once` 才会执行真实流程，且必须另获新现场授权并先解决姿态核验。旧 20261004 审计文件保持原样，它不接受新混合时长预抓取包，不能再作为新版入口直接运行。

最终逐文件部署仅更新新入口、对应测试及报告三个文件，保留原权限，重新核对 22 个冻结文件全部一致，配置未改；正式入口 close/2000 配置检查通过且未打开硬件。199 项隔离测试耗时 4.511 秒；正式两份代码 SHA 与已通过测试的候选相同。最新六文件部署摘要改用 `restore_backups/bottle-grasp-deployed-20261005.json`，10 月 4 日摘要保留作为历史。工程外审计的 `--self_test` 通过，硬件未打开；脚本已准备，真实入口未执行。

为排除主机解析层问题，再做不经过 Python 机械臂适配器的原始串口检查，仅 9 条精确 PRAD、0 运动。四次 `#001PRAD!` 均直接收到 `#001P1378!`；其余六轴回包分别为 1412、1378、2056、1214、1500、1112。原始 ASCII/十六进制保留在 `debug_logs/grasp-001-raw-readonly-20261005.json`。本次结果说明当前 001=1378 已在设备原始回包里，Python 解析没有将 1397 错读成 1378；仍不能据此断定是哪一级反馈硬件/固件出了问题。

截至本节记录，真实完整夹持仍未成功，闭爪候选 2000 未现场试夹，也未标定。机械臂保持诊断后的开爪姿态，没有继续运动。下一步先核实 001 反馈链/实际 PWM 与关节角及装载后的相机/TCP 几何，取得可支持姿态判断的证据；确认新目标、完整路径及现场安全后再授权一次抓取，不能取消到位检查或用目标值替换 PRAD 强行演示。

## 42. 2026-10-05 参考 car_vision，增加非 ROS 笛卡尔抓取入口

用户报告刚才机械臂没电，现已供电，并要求参考 `D:\BaiduNetdiskDownload\01.树莓派源码\src\car_vision` 的抓取思路做非 ROS 控制脚本。本轮实际读取 `dynamic_space_grab.py`、`static_space_grab.py`、`color_rect_pick_d.py`、`num_pick_d.py` 的抓取与测距调用，并读取 `arm_ik_sdk.py`、`Kinematics.py` 的末端 FK、IK、俯仰搜索与发布接口。参考的有效结构是“追踪稳定→深度反投影→当前末端/相机安装关系转换到基座 XYZ→IK 到目标→闭爪”。另一台机械臂的连杆、DH、相机矩阵、像素比例、经验毫米偏移、70°/10° 姿态及搬运/放置点均不直接复制，也没有引入 ROS2 或新依赖。

新增 `arm_grasp_pipeline/tools/bottle_cartesian_grasp.py` 和 `scripts/run_bottle_cartesian_grasp.sh`。它们共享现有相机/NPU/NoMachine 运行环境，复用 `TrackingBottleGraspDemo` 的原追踪、五帧新三维锁、RGB 身份、有限近场目标保留、实际完整 PRAD 和到位核验。唯一共享入口改动是 `bottle_depth_grasp.main` 接受可选控制器类型和阶段集合，默认行为保持旧值；新入口仅到 close/保持，不提供 lift。原抓取 shell 只增加识别新进程的互斥模式；原纯追踪文件不改。

新策略在原 110 mm / 40° 预抓取之后，对每个原 8 mm Cartesian 点在 0～40° 内搜索完整可达俯仰路径。请求角度非递增，每段至多改变 5°，优先保留旧角度。各候选以 PWM 量化后的 FK 检查 5～10 mm 位移、120 PWM 关节步幅；30 mm 以内强制请求水平姿态，随后由原预检再次核对完整路径及最后 6 mm 插入。没有可达完整路径就在第一步预抓取前拒绝。搜索只在动作前进行，缓存各候选 FK，不加入逐帧搜索或线程。规划中的未来 PWM/FK 仅为预测，执行仍获取新完整 PRAD，不能把预测值冒充实测。

一个有意义的离线改进案例：模型目标 `(0.360,0.001,0.115) m` 的旧 35° 点需要 122 PWM，原 120 上限拒绝。新路径只把前一段 102 mm 余量点从 40° 改为 39°，后面的旧角度保持不变；完整预检含最终插入通过，120 上限未改。原可达路径保留，`(0.300,0.001,0.100) m` 的水平末段无 IK 时仍在预抓取前停止，不搜索放宽限位或改变最终夹持方向。

新增六项 mock：保留原可达轨迹及配置、122 PWM 坏点的有效修复、末段无解提前拒绝、缺少完整反馈不发动作、原真实规划器的追踪/五帧测距/完整接近/一次闭爪保持、入口拒绝 lift。隔离完整 205 项测试通过，8.608 秒，0 failures/0 errors；全局禁止打开物理 `serial.Serial`。初次候选把请求角度和量化后的 FK 角度混用，测试因此拒绝正常水平点；已修正为用请求角度检验每段 5° 改变，同时保留实际 FK/到位角度检查。日志 `restore_backups/grasp-cartesian-tests-final-20261005.log`。两份 shell 的 `bash -n`、Python 编译、无硬件 close/2000 配置检查通过；`safe_close_ready=false`，2000 仍为试夹候选。工程外新审计 `restore_backups/bottle_cartesian_grasp_audit_20261005.py` 的 self-test 通过，真实执行未调用。

本轮 16:07 重新连接时香橙派已重新启动约 25 分钟，D435 位于 USB3，CH340 `/dev/ttyUSB0` 存在，没有相机/串口占用，上午部署六文件哈希一致。只读窗口 `debug_logs/grasp-partial-readonly-20261005-160740/` 发送 18 条 PRAD 后，六轴均无回复，按缺轴停止，0 运动；终端日志 `restore_backups/grasp-after-power-readonly-20261005.log`。随后不经过适配器直接查询六轴亦为空。用户明确回答“电源已开，控制板指示灯亮”后，最终原始只读检查每轴等待 0.8 秒，六轴仍完全无回包，6 条 PRAD、0 运动；证据 `debug_logs/grasp-cartesian-power-prad-20261005.json`。因此当前没有可用于实机的完整姿态或新目标坐标，不复用上午的数据，不自动初始化或抓取。指示灯和 USB 枚举不能证明舵机独立供电或串口回包链正常；根因未确定，不能确认上午的回读异常就是欠压，也不能继续宣称是某个舵机故障。

修改前板端六文件备份 `restore_backups/grasp-cartesian-before-20261005-161544.tar.gz`，本地备份 `D:\Agent\restore-backups\grasp-cartesian-before-20261005\`；隔离目录 `restore_backups/grasp-cartesian-staging-20261005/rk3588_ai/arm_grasp_pipeline`。新操作命令见指令合集第 9 项，设计与限制见 `arm_grasp_pipeline/docs/BOTTLE_CARTESIAN_GRASP.md`。真实验证的下一步先恢复完整 PRAD 并核对新姿态、新瓶子和完整轨迹，再获得当前路径的现场确认并执行一次夹持保持；本轮没有实际接近或闭爪，软件测试不能当作实物抓取成功。

最终八文件逐项部署完成，正式两份 Python 与隔离候选哈希一致，22 个冻结文件再次全部一致；原配置、纯追踪、bottle_demo 主体未变化。新版正式入口 close/2000 配置检查通过，`hardware_opened=false`。最后只修改了候选 FK 的变量命名和说明，六项相关回归再次全部通过。新完整部署摘要 `restore_backups/bottle-cartesian-deployed-20261005.json`，原六文件摘要同步更新，上午摘要另存为 `bottle-grasp-deployed-before-cartesian-20261005.json`。本轮真实运动包仍为 0；机械臂没有进入新预抓取、接近或闭爪。

## 43. 2026-10-05 再次恢复供电，取得新完整回读

用户再次报告供电恢复。16:39 核对 D435 位于 USB3，CH340 与 `/dev/ttyUSB0` 存在；串口正由用户打开的 `arm_tracking_demo/tools/arm_servo_tune.py`、PID 7002 占用。核对 `/proc/7002/cmdline`、工作目录及其 KeyboardInterrupt 退出路径后，仅向该进程发送 SIGINT；工具正常退出只关闭串口，没有 PDST 或姿态恢复。随后独占串口做三组完整只读查询，共 18 条 PRAD、0 运动，六轴分别为 `[1500,1914,1968,620,1500,1112]`、`[1500,1916,1968,620,1500,1112]`、`[1500,1914,1968,620,1500,1112]`。证据 `debug_logs/grasp-power-restored-prad-20261005-164054.json`。这证明本次回包已恢复，不能据此断定上午所有反馈异常的原因。

新只读 NoMachine 测距窗口完成 12 轮，72 条 PRAD、0 运动，目录 `debug_logs/grasp-partial-readonly-20261005-164132/`，终端日志 `restore_backups/grasp-power-restored-readonly-20261005.log`。本轮没有有效新三维锁，事件为 `target did not become RGB-stable` 或瓶身框触及图像边缘。实际检查最新图像：瓶子上部超出画面顶部，检测主要为 cup；当前初始目标仍只允许 bottle，不将截断瓶身、cup 或上午距离作为抓取坐标。

准备工程外一次性 `restore_backups/view_and_locate_20261005.py`：先核对新的完整六轴与本次姿态相符、夹爪确为 1112；仅一次 003=680 / 004=1500、300 ms 的视角调整，通过严格 5 PWM 回读检查后，运行原定位复用入口的 center 阶段。底层白名单拒绝初始化、其他关节调整、伸近、闭爪和 PDST；退出保持姿态。初次离线检查发现板端串口适配器没有本地版本的 context-manager 接口，改为既有 connect/close 后，禁止物理 `serial.Serial.__init__` 的模拟及白名单拒绝检查通过。没有修改项目动作源码或原追踪。已提出这次视角/定位范围的现场安全确认；确认前不执行。

用户确认现场安全后，16:54 实际只发送一次 `{#003P0680T0300!#004P1500T0300!}`；003 回读 665，超过该诊断 5 PWM 检查，停止而未进入追踪。目录 `debug_logs/grasp-view-locate-20261005-165433/`，12 条 PRAD、1 个视角包，接近/闭爪/抬升均 0。随后六轮只读窗口 `grasp-partial-readonly-20261005-165533/` 为 36 条 PRAD、0 运动，003 出现 665/680；新图 bottle 置信度约 0.79，但顶端仍被截断，没有有效三维锁。

用户另行授权一次原定位。17:00 的工程外定位入口在初始固定姿态检查处拒绝，6 条 PRAD、0 运动；该版未保存触发拒绝的完整快照，原因不能确定。之后三个完整快照均 `[1500,1915,1968,665,1500,1112]`，18 条 PRAD、0 运动，记录 `grasp-after-locate-check-prad-20261005-170123.json`。补齐启动快照日志，并改为依据原追踪 000/003 工作范围检查启动姿态，不要求这两轴落在未经必要性证明的固定点位附近；肩肘和夹爪检查仍保留。新检查没有放宽项目硬限位或抓取到位核验。执行同一尚未发送运动的定位授权，17:03 起始 003=664，目录 `debug_logs/grasp-track-locate-20261005-170334/`；45 秒内 25 个原定位包、288 条 PRAD，最终因无法稳定居中停止，预抓取/接近/闭爪/抬升为 0。没有自动重复这次已执行的定位。

定位日志中瓶身中心在约 y=177～303 px 间交替，003 在约 677～737 PWM 间反复修正，新深度约 0.249～0.269 m；这是本轮实际追踪现象，不可将帧间全部变化归为 YOLO 单独抖动。当前 60 PWM / 1.2 PWM-per-pixel 的抓取定位参数在此视角出现过冲。只在 `CartesianBottleGraspDemo._center` 使用配置副本将最大单步收紧到 20 PWM、俯仰增益限制到 0.3；仍复用原追踪，100 ms、14 Hz 上限、±18 px 和身份/新帧/PRAD 检查不变。阶段结束恢复配置引用，不影响旧抓取、纯追踪、IK 路径、120 PWM 接近上限或 5 mm / 2° 核验。薄入口日志改为记录实际采用的定位参数。

新增回归以 2 px/PWM 的近场响应场景证明原抓取增益会超时、新入口能稳定居中，并核对原配置及共享视觉源未变；7 项相关测试及完整 206 项通过（9.961 秒），全局禁止物理 `serial.Serial.__init__`。日志 `restore_backups/grasp-cartesian-centering-full-tests-20261005.log`。增量备份 `restore_backups/grasp-cartesian-centering-before-20261005-171020.tar.gz`；本地备份 `D:\Agent\restore-backups\grasp-cartesian-centering-before-20261005\`。继续实机前需要本轮收紧参数定位的现场确认，并重新获得有效完整瓶身/三维锁及完整路径；目前实际夹持尚未完成。

用户确认小步定位现场安全后，发现用户新启动的纯追踪模拟进程 PID 10508（末尾 `--dry_run true --no_show`，`run_bottle_tracking.sh`）独占 D435，导致只读窗口报 `No device connected`，与 USB 列表仍存在相机同时成立。精确核对 `/proc` 参数和退出源码后先 SIGINT；其当时处于 `rknpu_` 内核等待，五秒后尚未释放。仅对同一已确认模拟进程发送 SIGTERM 后相机释放，SDK 重新枚举 D435 `939622074520`。切换期间真实入口只做 6 条 PRAD、0 运动，没有从旧图自动动作。原追踪文件未改，不归因于相机断电或物理拔线。

17:20 设备独占后执行同一次尚未发送运动的小步定位授权，目录 `debug_logs/grasp-track-locate-20261005-172057/`，约八秒得到 `CENTER_READY`；35 个定位修正包、240 条 PRAD，最终完整回读 `[1500,1915,1968,690,1500,1112]`，完整瓶身框约 `(260,42,398,402)`，YOLO 约 10.4 fps。预抓取/接近/闭爪/抬升均 0，退出保持姿态。这是本轮收紧参数定位的实际通过记录，不等于已经完成抓取。

随后 `debug_logs/grasp-partial-readonly-20261005-172215/` 的 12 份新只读锁全部有效，72 条 PRAD、0 运动。深度约 0.256 m，目标约 `(0.265,-0.007,0.093) m`，总坐标散布 2.2082 mm。全部输入新笛卡尔完整轨迹检查，12/12 在第 10 接近点（30 mm 余量，开始强制水平）不可达；证据 `grasp-cartesian-current-preflight-20261005-172215.json`，禁止物理串口。没有挑选通过帧，也没有强行发出预抓取。

为指导实物摆放，仅作明确标记 `hypothetical_only=true` / `new_target_measurement=false` 的离线前向平移预测：各保留全部 12 份输入，平移 7 cm 的完整路径 0/12 通过，8、9、10 cm 均 12/12 通过；证据 `grasp-cartesian-hypothetical-placement-20261005.json`。这不是实物工作空间标定或新的目标锁。已请用户沿远离机械臂方向将瓶子平移约 9 cm，并在摆好、手移开后确认一次小步定位；确认前保持，不执行伸近或闭爪。移动后仍必须重新测距和检查全部当前路径，不能执行这些预测坐标。

用户确认已放远约 9 cm、现场安全并授权定位。新运行 `debug_logs/grasp-track-locate-20261005-172838/` 实际定位通过，7 个修正包、66 条 PRAD，未伸近或闭爪。随后 `debug_logs/grasp-partial-readonly-20261005-173016/` 取得 12 个有效新锁，72 条 PRAD、0 运动，实际深度约 0.337 m，完整回读约 `[1500,1913～1914,1968,708,1500,1112]`，目标约 `(0.347,-0.020,0.077～0.084) m`，坐标散布 7.2307 mm。全部 12 份实际观测的完整新笛卡尔路径均通过，选择的接近角度与旧轨迹相同，含最后 6 mm 插入。证据 `grasp-cartesian-current-preflight-grasp-partial-readonly-20261005-173016.json`，禁止物理串口。

已准备本轮一次完整试夹的具体范围并请求现场确认：重新小步定位与五帧新锁、保持 1112 开爪、110 mm / 40° / 五秒预抓取、分段伸近转水平、最后 6 mm 插入、候选 2000 / 1.8 秒闭爪保持，无抬升。模型目标是基座前方约 347 mm、右偏约 20 mm、基座坐标高度约 77～84 mm，并非从桌面实测的绝对夹持高度。确认前没有进入本轮预抓取或闭爪，2000 仍未标定，完整抓取尚未现场验证。

用户随后确认现场安全，授权本轮一次完整夹持。实际运行 `debug_logs/grasp-close-trial-20261005-173400/`：重新取得五帧稳定锁，坐标散布 1.86795 mm，完整路径和最后插入预检通过。仅发送一次开爪预抓取 `{#000P1473T0400!#001P1402T5000!#002P2260T5000!#003P1368T5000!#004P1500T5000!#005P1112T5000!}`，完整回读 `[1473,1392,2260,1368,1500,1112]`。TCP 核验偏差 5.9 mm / 1.4°，超过既有 5 mm 门限，停止后续动作；72 条 PRAD、1 个预抓取，追踪、接近、闭爪、抬升均 0，无初始化、PDST 或自动重试。日志 `restore_backups/grasp-cartesian-close-authorized-20261005.log`。这次授权已执行结束，实际夹持仍未完成。

用户现场描述夹爪距桌面约 13 cm、偏瓶身右侧、水平距瓶身约 17 cm，并认为应向上转约 45°才水平。这些是现场估计，不能将其直接写成 TCP 或手眼补偿。原轨迹本来在预抓取后配合伸近逐渐转水平，模型中的 40°不能证明实物绝对角度正确。后续 16 组完整 PRAD 和 4 次原始 001 查询共 100 条 PRAD、0 运动：001 仍约 1392～1394，原始 ASCII 同样偏低，不支持延迟到位或解析器误读；记录 `grasp-post-pregrasp-001-readonly-20261005-173400.json`。按当前模型保持 TCP XYZ 原地转水平无 IK，记录 `grasp-pregrasp-horizontal-only-preflight-20261005-173400.json`，没有盲发固定 45°转动。

准备了工程外肩轴小步候选 `restore_backups/shoulder_response_probe_20261005.py`，默认不打开硬件，仅允许精确 PRAD 和一次固定小步指令。模拟及拒绝未知/重复运动检查通过。该候选尚未获现场授权、尚未执行；晚间发现板端重启及姿态变化后，不再将下午姿态作为它的运动起点。

## 44. 2026-10-05 晚间继续：重启后重新核对现场

21:07 重新 SSH 核对，板端启动约两分钟，D435 在 USB3、CH340 与 `/dev/ttyUSB0` 存在。串口仅由 `arm_tracking_demo/tools/arm_servo_tune.py`、PID 3880 占用；精确核对参数、工作目录及 KeyboardInterrupt 仅关闭串口的退出路径后发送 SIGINT，正常释放设备，没有初始化或 PDST。11 个部署文件与最新摘要全部一致，22 个冻结文件全部一致，板端配置 SHA 仍为 `d8eeeb0ed211ab89673d9da76331f25aa0f1ef0d3695907c4b038419916c2e51`。

三组新完整快照为 `[1500,1912,1968,620,1500,1112]`、`[1500,1910,1968,620,1500,1112]`、`[1500,1912,1968,620,1500,1112]`，18 条 PRAD、0 运动；证据 `debug_logs/grasp-evening-resume-prad-20261005-210821.json`。这是新实际状态，不自动恢复或重用下午预抓取坐标。12 轮只读窗口 `grasp-partial-readonly-20261005-210835/` 再发 72 条 PRAD、0 运动，没有有效新三维锁。最新图像瓶子顶部截断、主要识别为 cup，YOLO 约 12.1 fps；不能把 cup、截断瓶身或下午深度冒充新抓取目标。

准备工程外一次性视角/定位入口 `restore_backups/evening_view_and_locate_20261005.py`：先核对本次完整六轴与打开的夹爪，仅一次 003=700、004=1500、400 ms，严格 5 PWM 到位后才复用新笛卡尔入口的 20 PWM 小步定位，最多 45 秒。模型预计从当前状态夹爪升高 31.1 mm、前向增加 26.6 mm；只是规划估计，不是实测。精确写白名单禁止肩肘、预抓取、伸近、闭爪、抬升及 PDST，模拟禁止物理串口且检查通过。已请求本次路径、线缆、夹口和现场急停确认；确认前本轮运动包为 0。

用户明确确认本次现场安全后，21:14 运行 `grasp-view-locate-20261005-211433/`，仅发送一次 `{#003P0700T0400!#004P1500T0400!}`，12 条 PRAD。003 回读 684，与目标差 16 PWM，超过这次视角诊断的 5 PWM 门限，停止且未进入追踪；预抓取、接近、闭爪、抬升均 0。没有重发 700，实际位移不能从 PWM 差直接断言。

紧接的只读窗口 `grasp-partial-readonly-20261005-211532/` 因 D435 被新后台模拟追踪 PID 5764（最后参数 `--dry_run true --no_show`）占用而报 `No device connected`，0 条 PRAD、0 运动。精确核对 `/proc/5764/cmdline` 和工作目录后先 SIGINT，未释放后仅对同一已识别模拟进程 SIGTERM；D435 `939622074520` 恢复可枚举。只停这个设备占用进程，未修改原追踪或旁侧云服务。

释放相机后的六轮只读窗口 `grasp-partial-readonly-20261005-211747/`，36 条 PRAD、0 运动，完整回读约 `[1500,1911～1912,1968,684～685,1500,1112]`；图像已识别 bottle，置信度约 0.83，但框顶边在既有 5 px 边缘条件内，仍不建立三维锁。已准备从这个实测姿态仅用 000/003、20 PWM / 100 ms 定位，不重发 700；本次视角授权已执行结束，另行请求小步定位确认。新抓取尚未执行到闭爪，不修改反馈值、5 mm / 2° 核验或标定。

用户确认本次小步定位现场安全后，`grasp-track-locate-20261005-212242/` 成功交接，17 个追踪包、132 条 PRAD；最终完整回读 `[1433,1913,1968,701,1500,1112]`，完整瓶框约 `(274,54,398,447)`，未发预抓取、接近或闭爪。随后 `grasp-partial-readonly-20261005-212327/` 得到 12 份旧测距入口接纳的观测，72 条 PRAD、0 运动；深度在约 0.294 m 与 0.321 m 间切换，基座坐标散布 30.699 mm，12 份完整路径均在第 10 点、30 mm 水平要求处失败。不是全部单点 IK 都无解：前五份该点无 IK，后七份单点可解但未找到满足既有转姿/步幅要求的完整路径。没有选一帧绕过预检，也没有进入预抓取。

## 45. 2026-10-05 目标像素与大窗口深度不一致的最小修复

工程外 `grasp_depth_roi_audit_20261005.py` 只允许精确 PRAD，默认不打开设备。一次有限采集 `debug_logs/grasp-depth-roi-audit-20261005-212813/` 共 72 条 PRAD、0 运动，记录 38 帧瓶子局部深度，结束后一次保存 `depth_rois.npz` 和元数据，仅留首尾两张 RGB 图，不增加正式流程逐帧存图。可复现的错误是：大窗口包含瓶身不同高度的深度层，选择的约 0.294 m 近层与同帧瓶框中心小窗口约 0.35 m 的深度不一致；原 `_target_lock` 却按瓶框中心射线投影。中心本身也有缺深度的帧。证据为 `roi_metadata.json`、`roi_summary.json` 及保存的局部原始数组，不能把深度切换全部归为机械臂运动或供电。

修复只用于新笛卡尔入口：`CartesianBottleVision` 在原深度/完整框检查通过后，检查目标中心周围 12×12 像素的中位深度，沿用既有有效数量、比例、深度范围及离散质量门限；若中心不合格或与大窗口选中层相差超过 15 mm，明确拒绝三维坐标。不会选择更远/更近的层来强求可达，也不改原距离或像素。薄入口只增加可选 `vision_type`，默认仍在调用时使用原 `BottleDemoVision`；原追踪及旧抓取的测距实现不变。未改手眼、TCP、40 mm 高度补偿、硬限位、120 PWM 接近限制或 5 mm / 2° 到位核验，未用规划命令替代 PRAD。

四项新增回归覆盖错层拒绝且不能触发运动、合格表面保留原深度/像素、中心缺深度拒绝、截断瓶身继续拒绝。首轮完整测试发现可选视觉类的默认值提前绑定，影响旧测试的运行时替换；改为调用时解析默认类后，完整 210 项通过（10.027 秒），全局禁止打开物理串口。日志 `restore_backups/grasp-depth-pixel-tests-final-20261005.log`。同一 38 帧原始数组的隔离回放拒绝 34 帧、保留 4 帧，保留深度均约 0.321 m；这是历史回放，不冒充新的实测。记录 `pixel_consistency_replay.json`。

修改前备份 `restore_backups/grasp-depth-pixel-before-20261005-213222.tar.gz`，本地 `D:\Agent\restore-backups\grasp-depth-pixel-before-20261005\`；隔离工程 `restore_backups/grasp-depth-pixel-staging-20261005/rk3588_ai/arm_grasp_pipeline`。三文件按已测试字节部署，22 个冻结文件保持一致，配置检查 `hardware_opened=false`、`safe_close_ready=false`。

部署后的新只读窗口 `grasp-cartesian-readonly-20261005-213850/`，72 条 PRAD、0 运动，12 轮全部因目标中心与窗口深度不一致拒绝，最后完整回读约 `[1433,1913,1968,704,1500,1112]`。尚没有可靠新五帧锁，未再执行预抓取、伸近或闭爪。对原 12 份输入增加 50 mm 前向位置的假设扫描均可达，但输入本身仍有深度问题，文件明确标为 `hypothetical_only=true`、`new_target_measurement=false`、`source_depth_reliable=false`，不能用其直接动作。证据 `grasp-evening-hypothetical-placement-20261005.json`。

已提出现场准备：在瓶身中间朝向相机处贴哑光纸条，并放远约 5 cm，再确认一次 000/003、20 PWM / 100 ms 定位及新的只读测距/完整路径检查。纸条用于试验能否取得可靠中心深度，不宣称保证成功；先得到真实新锁及路径，再确定夹持动作并取得对应现场确认。当前完整夹持尚未成功，2000 仍为候选。

等待现场准备时留下持续 NoMachine 只读窗口，精确进程 PID 8437，入口 `restore_backups/bottle_cartesian_readonly_20261005.py`，`GRASP_READONLY_COUNT=0`，运行目录 `debug_logs/grasp-cartesian-readonly-20261005-214836/`，终端日志 `restore_backups/grasp-evening-continuous-readonly-20261005.log`。21:49 核对仅该进程占用串口，最新图像年龄约 0.22 秒，审计当时 393 条精确 PRAD、0 运动。它拒绝所有非 PRAD 写入，不执行定位或抓取。继续动作前重新核对该 PID/参数，退出这个窗口并确认设备释放，不能同时运行另一个相机程序；新的现场准备/定位确认仍待回复。

## 46. 2026-10-06 通信恢复与运动后回读故障记录

最初 CH340 未枚举，`/dev/ttyUSB0` 不存在，追踪和手动工具均无法连接。用户恢复 USB 后 CH340 已枚举，但六轴 PRAD 与用户运动尝试都无响应；用户重新上电后，完整回读恢复到约 `[1500,1505,1500,1500,1500,1500]`。正式 RSUSB 环境下 D435/YOLO/PRAD 只读检查通过。

用户现场授权后，一次恢复旧观察姿态成功，日志 `restore-observe-20261006-202048/`；一次 45 秒原追踪验证 `track-window-20261006-202730/` 前段实际调整、对齐，后段目标类别波动及 003～005 回读丢失，退出后连续三轮仍缺 003～005，CH340 未断开。日志中的周期 TRACK 更新不是底层运动包的逐包审计，不能把 7 条周期调整日志当作确切发送包数；摘要中的 `commands_executed=0` 也不代表未发送追踪修正。

用户检查线缆并重新上电后六轴恢复。只读联合检查 `grasp-cartesian-readonly-20261006-203312/` 有 42 组完整快照、258 条 PRAD、0 运动；提前结束的最后一次查询不构成额外完整快照。它仅支持这段静止测试没有复现故障，不能据此排除所有相机/NPU并发影响或证明电源正常。之后获得观察恢复及腕部小步诊断授权，`wrist-link-diagnostic-20261006-203751/` 仅一次观察恢复包发出，后续六轴全无回包，腕部 640 小步被阻止，没有重发。没有电压、电流、固件运行或物理到位证据，故障原因仍不能写成已确定欠压、控制器锁死或舵机损坏。

## 47. 2026-10-07 用户手工近远点位的独立距离抓取脚本

用户重新定义检索 `[1500,2299,2450,910,1500,1112]`、最近 `[1500,800,2400,2400,1500,1112]`、最远 `[1500,700,1700,1850,1500,1112]`，明确近远同一前后轴、水平间隔 10.5 cm、近端高约 1～2 cm，闭爪改为这次手工确认的 1700，并要求任何目标都必经最近变形姿态。用户说明只有两个端点，没有实测中点。

新增 `tools/manual_distance_grasp.py`、独立 `config/manual_distance_grasp.json`、`scripts/run_manual_distance_grasp.sh`、相关测试及使用说明。它复用串口适配器，不调用原追踪、相机、NPU或旧 IK。新点位的命令范围只用于新入口，不改旧零点、几何、TCP、标定和限位；不把新 1700 写成旧抓取分支的闭爪标定。

流程为完整 PRAD 检查起点 → 最近开爪姿态 → 分步目标开爪 → 闭爪 1700 → 倒序回最近夹紧姿态 → 回检索夹紧姿态。输入限定 0～10.5 cm，0 cm 也执行最近变形；接近/回撤规划步最多 100 PWM，执行前与实际回读差不得超过 120。每步需新完整快照，000/004 精确保持 1500，005 容差 10、其他轴容差 20；失联、未到位或 Ctrl+C 停止后续指令，不重发、不自动打开或 PDST。真实起点必须已符合用户的新检索姿态，未知姿态拒绝自动恢复。

两个端点的中间默认是 PWM 分段插值候选，**不是已标定的笛卡尔直线或厘米映射**；端点等高不能证明中间等高，输入范围检查不能证明物理夹爪不超过远端。说明、计划及结果明确标为中间待验证、实际夹持未确认，支持在专用距离表中增加实测中点。5.25 cm 候选为 `[1500,750,2050,2125,1500,1112]`，不能称已实机验证成功。

在复制板端模块的隔离目录 `restore_backups/manual-distance-staging-20261007/rk3588_ai/arm_grasp_pipeline` 完成 9 项 mock（最终 0.048 秒），覆盖多个距离完整顺序、必经近点及倒序回撤、非法距离、错误/持物起点零运动、每段故障停止、缺回读、操作中断、增加中点和完整模拟日志；全局禁止物理 `serial.Serial`。首轮故障用例对适配器封装后的异常类型断言不符，修正断言后全通过，没有为测试取消控制门限。日志 `restore_backups/manual-distance-tests-20261007.log`。

本地旧文档备份 `D:\Agent\restore-backups\manual-distance-before-20261007\`，板端文档备份 `restore_backups/manual-distance-docs-before-20261007-162059.tar.gz`。本次仅制作和部署候选软件，没有新的真实运动授权或执行；当日只读确认 CH340、D435 在线且串口无人占用，不能把 10-06 姿态或故障状态直接当成 10-07 当前状态。使用方法见 `arm_grasp_pipeline/docs/MANUAL_DISTANCE_GRASP.md`。

正式入口部署后的 5.25 cm 完整 dry-run 成功，物理串口未打开；记录 `restore_backups/manual-distance-deployed-dry-run-20261007.log`。六文件部署摘要 `restore_backups/manual-distance-deployed-20261007.json`，包含新入口、专用点位表、测试、启动器、说明和本报告。部署后再次核对 22 个原追踪冻结文件全部一致。旧 20261005 摘要内报告文件的哈希属于旧文档版本，新报告以本次摘要为准，旧动作源码及配置未覆盖。

## 48. 2026-10-07 手工距离抓取的真实停止证据与只读检查

用户报告 5.25 cm 不运动、10.5 cm 停在最近变形姿态。实际读取板端日志：`manual-distance-20261007-175437/summary.json` 为起点 PRAD 缺 003～005，事件没有运动；`manual-distance-20261007-175656/` 起点 `[1500,2304,2450,929,1500,1112]` 通过检查，发出一次 `NEAR_OPEN` 全六轴 5000 ms 包，随后三轮查询六轴全部缺失，没有接近、闭爪、回撤或抓回包。17:57:31、17:57:57 两个目录只有空事件文件、没有退出摘要，不能把它们称为完整成功或推定发过动作。

17:59 重新检查 CH340、D435 在线、`/dev/ttyUSB0` 存在，串口无人占用，相关运动程序未运行。用底层 `Serial.write` 白名单只放行精确六轴 PRAD，原始两轮 12 条全部空回复，运动 0；证据 `restore_backups/manual-distance-prad-20261007.json`。用户回复现在亮灯后，18:03 正式入口只读检查得到新完整 `[1500,1502,1500,1500,1500,1500]`，不符合检索姿态，夹爪也不是打开 1112；6 条 PRAD、0 运动，审计 `restore_backups/manual-distance-check-audit-20261007.json`，运行目录 `manual-distance-20261007-180309/`。不能仅以亮灯或回复恢复确定欠压、固件锁死、线缆故障或实际机械位置。

本次只改独立手工距离入口及测试、说明：增加互斥 `--check_arm`，只读当前六轴、不提示距离、不初始化、不调用运动；终端输出起点查询及每段结果，停止摘要记录阶段与通过所有回读门限后实际确认的段数。保留原动作计划、到位容差、固定轴要求、必经最近姿态与倒序回撤，不用命令值冒充回读，不增加运动重发或失联自动继续。原视觉追踪及公共适配器未修改。真实完整抓取仍未验证。

本地修改前备份 `D:\Agent\restore-backups\manual-distance-feedback-before-20261007-180112\`，板端 `restore_backups/manual-distance-feedback-before-20261007-180111.tar.gz`。隔离目录继续使用 `manual-distance-staging-20261007/rk3588_ai/arm_grasp_pipeline`，相关测试全局禁止物理 `serial.Serial`；日志 `restore_backups/manual-distance-feedback-tests-20261007.log`。通过后逐文件部署，不覆盖点位表、公共模块或追踪文件。恢复检索及一次完整夹持需要本轮明确现场路径与运动确认，不把用户报告亮灯视为新运动授权。

最终 13 项 mock 全部通过（0.063 秒），包含只读模式不运动/不询问距离、未知起点只报告不恢复、缺回读的停止阶段、最近点失败不能继续、普通到位容差通过但固定轴不符仍不得计为完成。五文件部署摘要使用 `restore_backups/manual-distance-feedback-deployed-20261007.json`；旧摘要保留历史版本，本次不覆盖脚本点位表和公共适配器。

部署后 22 个冻结追踪文件全部一致，正式入口 5.25 / 10.5 cm 完整模拟均通过且禁止物理串口；日志 `restore_backups/manual-distance-feedback-dry-run-20261007.log`。随后三组新完整查询为 `[1500,1504/1502,1500,1500,1500,1500]`，18 条 PRAD、0 运动，记录 `restore_backups/manual-distance-current-before-confirm-20261007.json`。仅准备工程外 `manual-distance-one-shot-20261007.py`：允许一次已说明的恢复检索包及原 10.5 cm 完整计划，最多 18 个依次匹配的运动包，拒绝 PDST、未知包、重发和额外运动；底层白名单 mock 通过，准备和审查未打开物理串口。本轮恢复和完整抓回现场确认已提出，尚未收到；不得直接执行该审计入口。

## 49. 2026-10-07 5.5 cm 最近点停止与各轴时长兼容修复

新运行 `manual-distance-20261007-181835/` 距离为 5.5 cm，起点完整 `[1500,2304～2306,2450,929,1500,1112]` 通过；只发送了一次最近开爪包。后续完整回读 `[1500,791,2451,2382,1500,1112]`，其中 002 目标 2400、差 51 PWM，超过原 20 PWM 容差，未发送接近或闭爪。本次与此前六轴全无回包不同，不能复述为同一种通信掉线。原始只读八轮 48 条精确 PRAD、0 运动，002 持续 2451～2452；证据 `restore_backups/manual-distance-near-raw-prad-20261007.json`。

仓库旧固件 `y_servo.h` 的 `current` 为 uint16、`increment` 为 float，`y_servo.c` 按 20 ms 周期计算增量并写回整数；历史核验提醒小变化配长插值时间的截断问题。这是本地源码和历史事实，未核实当前控制板固件版本，不将其直接当作全部现场故障原因。

用户明确授权一次仅 002 → 2400 / 600 ms 的诊断，工程外 `manual-distance-servo002-diagnostic-20261007.py` 底层只允许已知 PRAD 和该一个精确包，不重发。新完整起点 `[1500,790,2452,2380,1500,1112]`，命令写入一次后完整回读 `[1500,789,2400,2381,1500,1112]`，随后三轮 002 均为 2400。用户确认看到小幅动作，仍开爪且无干涉。这支持短时小步有效、先前 50 PWM / 5000 ms 存在执行/反馈问题；不据此宣称完整抓取或所有固件问题已解决。诊断目录保留逐包审计和 before/after 数据，本次授权已执行完。

最小修复只在独立工具增加 `ManualDistanceArmAdapter`：每段的新完整真实回读作为时长依据，目标不变；变化较大用原时长，小变化缩短该轴 T，按 20 ms 单位保留约 1.5 PWM 更新余量，最低 20 ms，不超过原阶段时长。理想近点中 002 的 50 PWM 使用 660 ms，001/003 保持 5000 ms；整个阶段仍等待原时长、完整六轴和原到位门限，接近/回撤仍检查 120 PWM。各轴可能先后到位，因此修复后的实际整段路径仍须现场确认。固定轴、开爪/闭爪端点、最近必经点、目标和倒序回撤不改，不修改公共适配器、固件、零点或原追踪。只读、未知起点拒绝、无重发/自动恢复规则保留。

17 项 mock 最终全部通过（0.089 秒），物理 `serial.Serial` 全局禁止；包括旧均匀时长在控制器替身中复现 002 未更新、新时序完成多个距离往返、真实当前 PWM 决定时长、保留原整段等待、缺失/过期/模拟回读零运动、最近点续行只接受真实近点及保持倒序回撤。替身是时序故障模型，不声称已复现控制板全部固件行为。首次新增等待断言与替身默认 .15 s 不一致，将替身设为入口使用的 .2 s 后通过，未放宽控制门限。日志 `restore_backups/manual-distance-timing-tests-20261007.log`。

本地修改前备份 `D:\Agent\restore-backups\manual-distance-timing-before-20261007-182749\`，板端 `restore_backups/manual-distance-timing-before-20261007-182748.tar.gz`。沿用隔离 staging 测试，逐文件部署本次入口、测试及三份说明；部署摘要为 `restore_backups/manual-distance-timing-deployed-20261007.json`。旧 `manual-distance-one-shot-20261007.py` 的固定时长白名单不适用于新时序，禁止盲目执行；下一次续行须另建与新目标和时序匹配的审计入口，并获得新现场授权。当前 5.5 cm 目标 `[1500,748,2033,2112,1500,1112]` 仍是插值候选，实际距离和夹持尚未验证。

用户随后要求继续时 SSH 已断开，重新连接后系统 uptime 约 2 分钟，不能继续假定仍在最近姿态。新只读回读 `[1500,2306,2450,929,1500,1112]` 符合检索起点，6 条 PRAD、0 运动；记录 `manual-distance-20261007-202739/` 和 `restore_backups/manual-distance-timing-check-audit-20261007.json`。正式入口当时仍是旧字节；最终部署前再次备份 `manual-distance-timing-before-final-20261007-202858.tar.gz`，由本地 JSON 哈希表自动比对候选五文件后部署，避免手工转录哈希差错。22 冻结文件一致；部署后 5.5 / 10.5 cm 模拟均成功，另断言最近点命令真实使用 002 的 660 ms 时长，禁止物理串口，日志 `manual-distance-timing-dry-run-20261007.log`。

新工程外审计入口 `restore_backups/manual-distance-55-trial-20261007.py` 固定本次入口源码 SHA，限制从检索起点执行 5.5 cm 原计划最多 11 个运动包，逐段检查六轴目标及按新回读产生的时间，拒绝 PDST、未知包、重复和额外运动。白名单模拟通过，准备时未打开物理串口；当前仅准备并提出本轮完整抓取/抓回现场确认，尚未执行。不使用旧近点快照，不自动恢复观察姿态或使用未收到的旧完整授权。

## 50. 2026-10-07 审计子类包装递归错误与修正

收到本轮 5.5 cm 全流程现场确认后，执行一次 `manual-distance-55-trial-20261007.py`，目录 `manual-distance-55-trial-20261007-203155/`。起点两组完整回读约 `[1500,2304,2450,929,1500,1112]`。在最近点发送前打包函数递归，正式入口记录 `maximum recursion depth exceeded` 并停止；底层审计 12 条 PRAD、0 条运动，`steps_completed=0`。没有移动到最近点、伸近、闭爪或抓回，没有自动重试。本次是新审计包装的软件错误，不是现场舵机到位失败。

原因是打包函数使用 `super(ManualDistanceArmAdapter, self)`，审计入口替换模块中的工厂名为子类时，该表达式从子类再进入同一打包函数。最小修正为先用词法绑定的 `super()` 获取基类打包方法，再逐轴调用，不依赖可替换的模块工厂名。时长、目标、门限和停止规则未改。新增回归用真实继承关系和替换工厂重现审计环境；18 项最终全部通过（0.089 秒），物理串口全局禁止，日志 `manual-distance-timing-tests-final-20261007.log`。

通过后备份并部署入口和测试，更新同一部署摘要与审计入口的源码 SHA。额外直接运行同一个审计包装的完整 dry-run，11 段全部成功并检查 002 的 660 ms 字段，禁止物理串口、0 实际运动写入；日志 `manual-distance-audit-full-dry-run-20261007.log`。因用户要求失败不重试，代理未再次启动实机流程，已说明错误和修复，重新请求同范围单次现场确认；当前仍待新的实际运动验证。

## 51. 2026-10-07 20:37 重新授权后的实机停止及只读恢复

用户重新确认现场仍安全，并授权一次 5.5 cm 完整抓取和抓回。实际运行目录 `debug_logs/manual-distance-55-trial-20261007-203712/`：起点完整 `[1500,2304,2450,929,1500,1112]`，只发送一次最近变形包 `{#000P1500T5000!#001P0800T5000!#002P2400T0660!#003P2400T5000!#004P1500T5000!#005P1112T5000!}`。随后六轴查询三轮全部无回复，停止于 `NEAR_OPEN`，确认完成段数 0；底层审计 30 条 PRAD、1 条运动，接近、闭爪、回撤、抓回和 PDST 都为 0。没有自动重试，该轮单次授权已执行结束。

用户现场确认仍只变形到中间姿态，指示灯没有熄灭。停止后独占串口的六条原始 PRAD 同样为空，证据 `raw-after-stop.json`；CH340、`/dev/ttyUSB0` 仍存在，香橙派没有重启，内核未发现这次动作附近的 USB 断开/重新枚举，证据 `device-after-stop.json`、`usb-kernel-lines.json`。本入口未打开相机或 NPU。上述证据不能确定供电、TTL 接线、控制板固件或反馈链哪一项异常；灯亮不代表这些环节已经验证正常。

20:43 发现用户后开手动工具 PID 4607，启动时间为 20:41:03，晚于实机停止，不能归因于它导致 20:37 失联。核对准确参数、目录及退出路径后，仅 SIGINT 该工具正常释放串口，不发送 PDST 或恢复动作。20:44 独占原始查询得到 `[1500,789,2400,2382,1500,1112]`；之后按正式 .8 秒查询时限取得三组新完整快照 `[1500,791,2400,2382,1500,1112]`、`[1500,789,2400,2384,1500,1112]`、`[1500,789,2400,2382,1500,1112]`，各组约 .066～.072 秒。原始查询和三组检查共 24 条 PRAD、0 运动，证据 `raw-after-tool-close.json`、`prad-recovered-stability.json`。002 已回读到 2400，符合最近姿态的原到位门限；恢复原因未知，不能证明通信故障已永久解决。

准备工程外 `restore_backups/manual-distance-55-near-continuation-20261007.py`，默认只模拟；真实续行须新现场授权。固定正式入口源码 SHA，核对距离表仍仅两端点，先新读六轴确认最近开爪姿态，再执行原剩余 10 段：四段接近到 `[1500,748,2033,2112,1500,1112]`、闭爪 1700、四段倒序回最近、抓回检索夹紧姿态。不重发已完成的最近变形，底层拒绝未知目标/时间、额外动作、PDST；任何失联或未到位仍停止，不重试。普通公开入口依旧只接受检索起点，没有自动续行。相同入口的 10 段完整 mock 成功，禁止物理 `serial.Serial.__init__`、0 真实运动，日志 `manual-distance-55-near-continuation-mock-20261007.log`。已提出新的续行现场确认，确认前未执行接近或闭爪；实际中间距离及完整夹持仍待验证。

## 52. 2026-10-07 20:58 用户重新上电并恢复检索后继续

用户报告已恢复平时检索姿态，并确认先重新上电后 `set` 才成功。这是现场操作记录，不能确定此前通信中断的根因，也不能断言仅靠重新打开主机串口恢复。代理没有执行上述恢复动作。新检查香橙派 uptime 约 34 分钟，CH340 `/dev/ttyUSB0` 存在、无人占用；ModemManager、brltty 均未运行，所查 20:30～20:58 服务日志没有记录。仅支持这段检查未发现这些服务干扰，不证明控制板电源或固件正常。

独占串口、底层仅允许精确六轴 PRAD，三组实际快照为 `[1500,2304,2450,925,1500,1112]`、同前、`[1500,2304,2450,910,1500,1112]`，均通过原检索起点检查，18 条 PRAD、0 运动。证据 `restore_backups/manual-distance-search-recheck-20261007-2058.json`。用户恢复后已经不是最近姿态，上一节的近点续行入口不适用，不能沿用旧快照或自动恢复到近点。

正式动作源码不再增加未经证实的修复，不延长或跳过到位门限、不重发。另准备工程外 `restore_backups/manual-distance-55-search-audit-20261007.py`：默认无硬件模拟，真实运行需本轮新的现场授权；固定正式源码 SHA、核对距离表仍只有近远两端，以原公开 `main` 从检索点执行 5.5 cm 的 11 段。仅额外保存实际串口 `read` 返回的非空字节和 `write` 数据至 `raw-serial.jsonl`，保留时间戳，用于区分无字节、解析异常和未到位；底层限制逐段目标及时间、禁止未知包、额外运动和 PDST。正式工具、公共适配器、固件、配置及原追踪不变。

默认完整模拟通过，禁止物理 `serial.Serial.__init__`，日志 `manual-distance-55-search-audit-mock-20261007.log`。另用完整串口替身运行相同入口的真实分支，11 个模拟运动、138 个模拟 PRAD 全部通过，断言最近点 002 的 660 ms，日志 `manual-distance-55-search-audit-transport-mock-20261007.log`；这些审计数字只属于替身，不是真实运动。这轮代理仍为 18 条真实 PRAD、0 真实运动；完整中间距离抓取尚未验证，等待本轮现场路径与单次授权。

## 53. 2026-10-07 21:08 授权完整演示，但新起点已不符

用户明确回答“安全，现在完整演示一次，不要限制时间”。按此前提出的检索 → 最近变形 → 5.5 cm 候选 → 1700 闭爪 → 倒序退回最近 → 抓回检索夹紧的范围，仅启动一次 `manual-distance-55-search-audit-20261007.py --execute`。没有添加流程总时长上限；原分段插值、串口查询时限与到位失败停止仍保留，不把“不限总时间”解释为绕过安全门限或无限重试。

执行前端口无人占用、部署五文件哈希一致、22 个原追踪冻结文件一致。运行目录 `debug_logs/manual-distance-55-search-real-20261007-210818/`；初始六条真实 PRAD 的原始回包为 `[1500,1504,1500,1500,1500,1500]`，001 与检索要求 2299 相差 795，005 也不是开爪 1112。程序在 `SEARCH_CHECK` 停止，底层审计运动包 0、PRAD 6，最近变形、接近、闭爪、回撤、抓回及 PDST 全部 0，未自动初始化、未重试。原始 `raw-serial.jsonl` 支持这是实际收到的回包，不是解析器从命令目标制造的姿态。

随后独占两组只读完整查询，状态分别 `[1500,1504,1500,1500,1500,1500]`、`[1500,1503,1500,1500,1500,1500]`；证据 `post-start-stop-prad.json`，12 条 PRAD、0 运动。本轮共 18 条真实 PRAD、0 真实运动。香橙派 uptime 约 45 分钟、设备仍在线且无人占用，所查 20:58 之后内核日志无相关 USB/reset/error 记录，证据 `device-after-start-stop.json`；不能由此排除机械臂控制板独立重启或确定姿态变化原因。

当前回读不再是第 52 节的检索姿态。已向用户核对确认安全后是否又重新上电、实物目前是否上电初始姿态；不自动恢复检索，不使用过期的近点续行或 20:58 快照，未将本次起点停止写成完整实机演示成功。任何额外恢复动作须明确当前路径及获得对应现场确认。

用户随后明确确认“现在是重新上电的初始姿态”。据此只准备工程外 `restore_backups/manual-distance-55-restore-search-20261007.py`：先新完整回读核对六轴上电点 `[1500,1500,1500,1500,1500,1500]`（仍按原固定轴和回读容差），仅经本轮额外授权才用 5000 ms 恢复检索 `[1500,2299,2450,910,1500,1112]`；恢复的完整实测检查通过后才调用原 `run_cycle` 执行同一 5.5 cm 原 11 段。最多 12 个严格按序匹配的运动包，原始收发审计、源码/距离表核对、失败停止和无总时长上限保留；默认只模拟，不改公开入口的“不自动初始化”要求。

5 个无物理串口用例通过：完整 12 段、错误起点零运动、恢复未到位仅一包且阻止抓取、最近变形通信异常只到该阶段且不重发、默认无硬件模拟。串口替身模拟包数不能当作实机动作；日志 `restore_backups/manual-distance-55-restore-tests-20261007.log`。该入口此时只准备及测试，未执行真实恢复或抓取，须确认从当前初始姿态恢复检索及后续完整路径的现场安全，不能以已结束的检索起点演示授权自动执行新增恢复动作。

## 54. 2026-10-07 21:17 授权恢复并完整演示，最近变形后缺 003～005

用户明确“确认”本轮从上电初始姿态恢复检索并完整抓取/抓回的范围。执行前核对端口无人占用、审计入口与本地哈希相同、正式五文件一致、22 个原追踪冻结文件一致。仅运行一次 `restore_backups/manual-distance-55-restore-search-20261007.py --execute`，没有总流程时间上限、没有自动重试；目录 `debug_logs/manual-distance-55-restore-real-20261007-211746/`。

新起点 `[1500,1504,1500,1500,1500,1500]` 通过上电姿态检查，发出一次全六轴检索恢复包、5000 ms，随后完整回读 `[1500,2295,2450,910,1500,1112]`，严格固定轴/开爪及原门限通过。原 `run_cycle` 再读 `[1500,2296,2450,910,1500,1112]`，确认检索起点，随后一次最近变形包 `{#000P1500T5000!#001P0800T5000!#002P2400T0660!#003P2400T5000!#004P1500T5000!#005P1112T5000!}`。

最近变形后的三轮查询均只有 000～002 回复，分别约 `[1500,787～788,2400]`，003～005 没有字节；正式结果为 `PRAD missing required servo IDs [3,4,5] after 3 attempt(s)`。确认完成 1 段（恢复检索），停止于 `NEAR_OPEN`。实际审计为 2 个运动包、42 条 PRAD；接近、闭爪、回撤、抓回及 PDST 均 0，未自动初始化第二次、未重发或续行。本轮授权已执行并结束，完整实机夹持仍未完成。

停止后独占串口做原始正序六轴查询，每轴观察 2 秒，仍仅 000～002 回复，003～005 空；再倒序先查询 005/004/003，仍为空，随后 002/001/000 各在约 .008～.010 秒内回复。两轮合计 12 条精确 PRAD、0 运动，证据 `raw-post-stop.json`、`raw-reverse-order-prad.json`。整轮代理合计 54 条真实 PRAD、2 个运动包。原始 `raw-serial.jsonl` 直接记录最近变形后收到的九个 000～002 回包及完整查询序列，支持“这段时间 003～005 没有收到原始回复”，不能用换查询顺序或 Python 解析器修复来解释当前证据。

`device-after-stop.json` 显示串口无人占用、香橙派 uptime 约 57 分钟、CH340 在线、所查 21:17 之后内核无相关 USB/reset/error 记录。本入口没有打开相机或 NPU。仓库旧协议核验曾记录总线转发与本地 PWM 双路径，以及 003～005 无总线回包但可能实际动作；当前控制板固件版本和真实接法未核验，不能把这些历史记录当作现在的根因、不能宣称具体舵机损坏或供电已证实异常，也不能将命令 PWM 冒充这三轴的新实测状态。

已请用户仅观察最近姿态下腕部/夹爪是否实际动作、夹爪是否保持全开，以及 003～005 电源/信号线是否拉紧或松动；此时尚待现场回复，不再次运动或擅自复位。没有依据放宽门限、跳过缺轴或修改原追踪。当前没有新的完整六轴状态可用于接近或闭爪。

## 55. 2026-10-08 恢复 bottle 追踪：检索姿态与旧追踪范围不兼容

用户报告当前姿态的 YOLO 追踪失效，要求恢复瓶子追踪。SSH 10.78.139.224 正常，香橙派本次已重新启动；D435 USB 3 与 CH340 在线，起初没有任何追踪/相机/手动工具进程，也没有当天新追踪日志。原 22 个冻结追踪文件全部匹配，不是抓取开发覆盖了原追踪代码。

先执行工程外只读诊断 `restore_backups/tracking-readonly-20261008.py`：底层仅允许精确六轴 PRAD，三组真实回读均为 `[1500,2295,2450,925,1500,1112]`，18 条查询、0 运动。随后禁止打开物理串口，做 60 帧 D435/YOLO/RGB 关联测试，正常检测 person/chair/bottle。相机画面主要为对面桌面/人员，bottle 框较小且初次检测有漏帧；这不能证明相机、NPU 或 YOLO 模型整体失效。证据 `debug_logs/tracking-readonly-20261008-171005/{prad.json,vision.jsonl,rgb-030.jpg,latest_debug.jpg}`，本地图片 `restore-backups/tracking-repair-20261008/`。

确认姿态阻塞：把实际完整回读送入原 ArmMotion 的只读状态校验，在物理串口全局禁止的进程中明确复现 `Servo001 measured PWM 2295 outside safety range [767,2233]`。该姿态接近第 10 项手动抓取检索点，并非第 7 项的旧观察点。即使出现稳定 bottle，旧追踪也不能使用这组越出其既有范围的状态发运动。初次辅助诊断误用了系统 Python，随后夹具漏填 snapshot.attempts，均在无物理串口阶段退出；改用项目环境、按实际类型填写后完成验证，没有升级依赖或改限位。证据 `tracking-pose-check.json`。

用户确认目标并明确授权“5 秒恢复旧观察姿态，再持续追踪，004 固定、夹爪打开、不伸近、不闭爪”。工程外一次性入口 `restore_backups/restore-tracking-20261008.py` 在新的完整起点通过后，只允许指定恢复包一次及原 000/003/固定004 的 100 ms 追踪包；禁止 PDST、未知轴、重复恢复和闭爪。默认仅打印计划、不打开硬件，11 项底层白名单 mock 通过。真实恢复目标 `[1500,1909,1968,620,1500,1112]`、5000 ms，回读 `[1500,1916,1983,620,1500,1112]`，按原门限通过；随后原追踪识别 bottle 并真实修正。目录 `debug_logs/restore-tracking-20261008-171925/`、控制台 `restore_backups/restore-tracking-real-20261008.log`。该运行最终审计 1908 条 PRAD 尝试、1 次恢复、194 次追踪尝试，不初始化第二次、不闭爪、不抬升、不发送 PDST；持续运行由代理为核对目标主动正常停止，不是程序自动超时。

目标核对及撤回试验：代理先根据画面把十字附近约 61 像素高的瓶子判断为非用户目标，尝试加入 120 px 尺寸筛选。候选 235 项 mock 通过（10.179 秒），首轮新增夹具缺传感器时间戳产生 6 个错误，修正夹具后通过；临时上线时只显示原始小框、没有发追踪运动。用户随后明确回答“是，就是这个小框里的瓶子”，证明该筛选不符合实际目标。已完整撤回两处追踪代码改动并移除本轮新增测试，保留试验源码/日志在工程外备份；未用大小或深度覆盖用户的目标判断。235 项属于撤回的试验，不宣称为最终新追踪版本。最终不增加检测框尺寸门槛、深度门槛或其他控制限制。

17:39 从当前姿态恢复原启动器，沿用本轮已授权的持续追踪，不再次初始化。当前程序 PID 5648、启动 shell PID 5642，目录 `debug_logs/track-window-20261008-173915/`，终端日志 `restore_backups/tracking-confirmed-target-real-20261008.log`。17:40 的实际日志有 9 个 `TRACK_STREAM_WRITE`、同一 track_id=1 已稳定居中，`dry_run=false`、`remaining_s=null`，无 `TRACK_IO_FAULT`；当前回读约 `[1447,1913～1914,1968,860,1500,1112]`。NoMachine 的 OpenCV 图持续更新；目标居中时 `updates={}` / CTRL=0 是保持姿态，下一次新目标偏离中心后继续修正。实时状态和 PID 会变化，应以新日志为准，不当作固定点位。已恢复实际追踪，不宣称自动抓取或夹持完成。

最终持久修改只有说明：`指令合集.md` 第 4 项明确区别旧观察姿态与手动抓取检索姿态；本报告及交接书更新现场状态。原追踪启动器、入口、TargetTracker、串口、运动模块、模型、标定及限位最后再次与原 22 文件冻结清单完全一致。本地恢复时按 LF 规范化摘要检查，避免将 CRLF 差异误判为用户改动；保留其他 dirty Git 文件及抓取开发。

备份：本地 `D:\Agent\restore-backups\tracking-repair-20261008/before/`；板端 `tracking-restore-docs-before-20261008-171902.tar.gz`、`tracking-near-before-20261008-172604.tar.gz`、`tracking-size-attempt-before-removal-20261008-173844.tar.gz` 及本轮交接书原件备份。恢复后的追踪没有新增速度或初始化行为，长期启动仍用第 4 项；从第 10 项检索姿态切回来时，必须先现场确认路径，再按第 7 项恢复旧观察姿态，不能反复启动或擅自放宽 001 的上限。

## 56. 2026-10-08 减小持续追踪的上下修正

用户明确要求减少镜头上下移动幅度、按目标直接瞄准。本轮只调整已有 RGB 中心反馈，不增加搜索、框尺寸过滤或抓取流程。检查原连续模式发现配置上下增益 0.6 被运行时翻倍为 1.2 PWM/像素，水平只有 0.3；原上下单次上限也是 60 PWM，约 50 像素误差便触及最大修正。这能证明软件纵向设置较激进，不能仅凭它确定全部实际过冲来自软件或宣称已经排除硬件延迟。

最小修改：`visual_centering.py` 增加可选的上下单次上限，默认 None 保留其他模式原行为；`tools/d435_yolo_grasp.py` 仅在连续 track 模式保留上下基础增益 0.6，并设上下上限 min(30, 用户的总步幅上限)。水平增益仍 0.3、水平最大 60 PWM、14 Hz 频率上限、100 ms 插值、18 像素死区均保留。未改 Servo001 范围、相机标定、运动点、串口协议、目标关联或 YOLO。`run_bottle_tracking.sh` 只更新启动文字，命令与入口不变。按瓶子中心偏差持续修正，居中后保持；没有上下巡扫。未校准像素到舵机角度的精确对应，不能承诺单个动作一次必然瞄准。

验证：新增 `tests/test_tracking_pitch.py` 覆盖双向垂直误差扫描、30 PWM 限制、死区、横向响应完全一致、接近中心与饱和时修正减半、用户更小总步幅优先、旧模式行为和关节边界；更新 `tests/test_visual_tracking_debug.py` 原运行配置断言，继续检查其他动作模式未变。隔离目录 `restore_backups/tracking-pitch-staging-20261008/rk3588_ai` 全局禁止物理 serial.Serial，相关 65 项测试通过（1.495 秒），语法、CLI --help 和 bash -n 检查通过。首次仅旧断言要求上下也翻倍而失败，按本次用户要求修改后通过，未放宽安全检查。最终日志 `restore_backups/tracking-pitch-tests-final-20261008.log`。

沿用用户已授权的持续追踪和本次幅度调整，不新增初始化或其他动作。正常 SIGINT 退出旧 PID 5648，旧 RKNN 捕获中断后日志显示 inference returned None / exit 2；这是主动退出发生于推理期间，不是一次新的自发断流。保持姿态、未发 PDST。逐文件核对原哈希后部署，启动新原入口，无再次恢复姿态。新 shell PID 6335、Python PID 6341，运行 `debug_logs/track-window-20261008-175045/`，控制台 `restore_backups/tracking-pitch-real-20261008.log`。17:51 检查 RGB 图持续更新、bottle track_id=1 稳定、ALIGNED、dry_run=false、remaining_s=null，完整反馈约 [1447,1913～1916,1968,859～860,1500,1112]。目标已居中，初次检查没有实际修正包；软件保证指令上限变小，移动瓶子后的实际过冲效果仍待现场观察，不宣称完成了新的垂直实机性能测试。

修改文件：上述三个源码/脚本、两个测试、指令合集、本报告及交接书。指令合集第 4 项仍使用原命令，明确上下 30 / 水平 60。原 22 文件冻结清单保留，核对仅 visual_centering.py、tools/d435_yolo_grasp.py 和 run_bottle_tracking.sh 三处符合这次明确要求的差异，其余 19 项完全一致；不覆盖冻结基线掩盖修改。保留已有 Git 未提交工作，HEAD 35c762d4cdb8e2878dbd3745bb59530518827df0。

备份在项目外：本地 `D:\Agent\restore-backups\tracking-pitch-before-20261008/`，板端 `restore_backups/tracking-pitch-before-20261008-*.tar.gz`、`tracking-pitch-tests-before-20261008.py`；部署摘要 `tracking-pitch-deployed-20261008.json`，含更新后的文件哈希。下一步在 NoMachine 观察上下移动瓶子时的跟随和过冲；抓取/夹持问题继续按前面独立记录恢复，本轮未接近、闭爪或抬升。

## 57. 2026-10-08 追踪再次暂停：运动后缺 003～005 回读

用户反馈追踪一会儿后不再追踪。检查运行 `debug_logs/track-window-20261008-175045/`、PID 6341 仍在，D435 与 CH340 在线，OpenCV 图片继续更新；不是总时长结束或 YOLO 退出。该运行已记录 140 次真实 TRACK_STREAM_WRITE。约启动 194.2 秒后，异步运动后的状态查询连续三轮缺 003/004/005，报 `PWMReadbackError: PRAD missing required servo IDs [3,4,5] after 3 attempt(s)`；后续只读重试也分别缺 [3,4,5]、[3,5]、[3]、[4]。检查时共 8 条 TRACK_IO_FAULT，无 TRACK_IO_RECOVERED，rearm_required=true。

已核对调用链：串口线程 tracking write → get_actual_pwm_snapshot → read_required_pwms（三轮、各轴 0.8 秒超时）→ 缺轴异常 → collect_completed_io 设置 HOLD IO / R after repair。已发运动结果无法确认时需要人工重新允许，自动目标重锁不会绕过此状态。随后也发生目标丢失和 expired / track_switched，但当前明确阻塞为回读故障，不能只按识别阈值或过期锁解释。

保持现有窗口和只读 PRAD 重试；本轮不打开第二个串口、不触发 R、不重启真实追踪、不初始化或闭爪。CH340 在线只能说明 USB 适配器在，不能证明其下游 3～5 号供电和信号完整。内核检查未见本运行后的 CH340 断开/reset；系统 dmesg 不支持 --since，已改按单调时间过滤确认。未测电压电流或控制板固件，不能断言欠压、接线或固件故障。完整六轴回读恢复后，用户在窗口按 R 重新稳定锁定；未恢复时 R 不会绕过检查。

证据摘要 `restore_backups/tracking-stop-diagnosis-20261008.json`，原事件和异常栈在该运行 events.jsonl 与 `restore_backups/tracking-pitch-real-20261008.log`。仅更新本报告和交接书，未改上下幅度调整及串口源码，诊断发送的新运动命令为 0。下一步重点检查腕部/夹爪舵机下游供电、信号链和控制板响应。

## 58. 2026-10-08 最近绿框出现却不动：当前检索姿态越出旧追踪范围

重连 SSH 后检查三个最近运行：17:50:45 跟随过 140 次后缺轴；18:34:57 仅一次实际追踪发送，随后运动后六轴缺回复，退出最终回读与目标不符；18:36:57 是用户最近描述对应的零运动运行，有 12 条 TRACK_IO_FAULT，原因均为 MotionSafetyError: Servo001 measured PWM 2295～2296 outside safety range [767,2233]。用户随后退出，当前无追踪/手动/Viewer 进程；不能继续用 17:50 的在线状态描述当前。

代码核对：绿框和绿线颜色只看 TargetTracker.motion_allowed，表示视觉目标稳定关联，并没有检查 ArmMotion 是否通过完整反馈及姿态校验。18:36 日志确实识别并关联 bottle，但未记录任何 TRACK_STREAM_WRITE。后面 no_target 表示瓶子漏检/离开当前检测结果，故绿框消失；这不能证明 YOLO 全局损坏。此次不能只按之前的串口缺轴解释。

在无人占串口后，用全局 Serial.write 白名单仅允许精确 #000～005PRAD!，新做三轮查询，均完整：[1500,2295/2296,2450,910,1500,1500]，18 条 PRAD、0 新运动命令。证据 restore_backups/tracking-green-frame-readonly-20261008.json。当前近似手动抓取检索姿态，001 超出旧追踪 2233 上限，005 也不是打开 1112；尚未证实这段姿态改变由何种具体操作造成。软件没有无限时间结束问题；恢复观察姿态前不能让追踪硬越界或把夹爪反馈冒充打开。

复用项目外旧一次性恢复入口，另存 restore_backups/restore-tracking-current-20261008.py，仅更改预期当前状态为上述新六轴值及日志前缀；原恢复目标 [1500,1909,1968,620,1500,1112] / 5000 ms、一次恢复白名单、只允许后续000/003/固定004、禁止闭爪/抬升/PDST 保留。默认计划输出不打开硬件；语法与实际旧适配器 dry-run 模拟恢复通过，物理 Serial 全局禁止。真实执行前将重新查询当前值并校验；本轮具体恢复（含打开夹爪）与持续追踪的现场确认已提出，尚未收到，不运行 --execute。

持久修改仅指令合集、报告和交接书：解释视觉绿框与控制放行的区别，标注越界必须恢复第7项旧观察姿态，R不改变真实姿态。没有再修改纵向增益、目标关联、标定或限位。文档已在两端项目外备份；继续前读取最新状态，不能复用已经结束的单次真实动作授权。

### 第58节执行补充：本轮现场确认已收到，恢复与真实跟随通过

用户随后明确确认夹爪为空、恢复路径安全，并授权这次5秒恢复及持续追踪。核对三个已部署追踪源码哈希不变且串口无人占用后，仅执行一次 restore-tracking-current-20261008.py --execute。新起点 [1500,2298,2450,910,1500,1500] 通过预期姿态检查；恢复一次5000 ms，完整反馈 [1500,1916,1983,620,1500,1112] 按旧40 PWM到位门槛通过，夹爪确实打开1112。随即调用原追踪运行，PID 8104，目录 debug_logs/restore-tracking-current-20261008-184351/，控制台 restore_backups/restore-tracking-current-real-20261008.log。

后续检查221条 TRACK_STREAM_WRITE，底层 motion-write-attempts.jsonl 共222条（一次恢复＋221次追踪），没有 TRACK_IO_FAULT。已恢复实际跟随，最近一次发送距检查仅1.35秒；自动重锁已有19次，瓶子漏检/框形变化时绿框会暂时消失，恢复可靠识别后自动重新锁定，而非定时退出。下载调试图到本地备份确认有绿框/绿线；该单帧仍显示 HOLD observation became stale during processing，属于瞬时帧时效检查，后续日志继续真实发送，并非持久卡住，不据这一张图删除时效检查。保留上下30PWM设置，不调整识别阈值或限位，不触发接近/闭爪/抬升，不发PDST。

当前窗口仍运行，避免再次启动其他相机/串口进程；退出用Q/Esc/Ctrl+C。前文“尚未收到授权”的内容是执行前阶段记录，已由此补充更新；本次恢复单次授权已经执行完，持续追踪沿用当前确认。再次初始化仍需新现场确认。

## 59. 2026-10-08 左右响应增益与0号命令未达目标的新证据

用户反馈上下比左右快。确认原连续模式 yaw 增益0.3、pitch增益0.6 PWM/像素；近期日志还有漏检停发/自动重锁，控制频率约1～4.8Hz而YOLO约9～13FPS，不能把全部速度差都归因于增益，更不能只由香橙派CPU负载判断。采用最小软件修改：tools/d435_yolo_grasp.py中yaw基础增益的运行倍率从2改4，实际0.3→0.6；上下增益0.6、上下30PWM、左右60PWM、14Hz上限、100ms插值、死区、目标关联、限位及所有其他模式保持原设置。中小水平偏差修正增强；大偏差已饱和60PWM时不会再翻倍。

更新tests/test_visual_tracking_debug.py中的实际运行配置断言，新增基于run_profile配置的方向/幅度/俯仰保持/关节边界测试。隔离目录restore_backups/tracking-yaw-staging-20261008/rk3588_ai，全局禁止物理serial.Serial，66项相关测试通过（1.415秒）并完成语法检查。日志restore_backups/tracking-yaw-tests-20261008.log。仅部署源码与该测试，不升级依赖。

准备从当前姿态重启时，正常中断旧PID8104，退出最终状态核对失败：末几次0号目标1298/1297/1296，回读一直1238，退出TRACK_STREAM_FINAL readback_reached=false、mismatches={0:1238}，不是新的相机断流。更早目标1238时也曾连续回读1178，之后才跳到1238。之后独占串口白名单仅PRAD，新三轮完整查询均为[1238,1909～1910,1968,952,1500,1112]，18条查询、0动作；原ArmMotion姿态和夹爪要求通过。首次只读辅助脚本漏传明确kinematics backend而退出，修正为仅用于状态校验的mock后验证完成，未调用运动学运动。证据restore_backups/tracking-yaw-start-readonly-20261008.json及旧运行退出事件。

这证明左右通道的目标与控制器反馈存在未达到问题，不能断言只要把增益翻倍就一定快。PRAD是控制器PWM反馈而非机械轴编码器，无法由它测量实际转速；当前控制板版本、物理舵机、总线处理与偏移参数未核实。仅静态查阅旧y_servo.c/current/increment/bias实现作为参考，未修改或烧写固件、零点、偏移或限位，不能据旧源码证明当前根因。因退出未确认末动作，不直接重启覆盖该状态。

准备项目外tracking-base-diagnostic-20261008.py：新起点必须与[1238,1910,1968,952,1500,1112]匹配，004/005精确固定，仅0号一次1238→1298、300ms，后续完整回读、10PWM到位容差，不重试运动、不启动追踪、不改变其他轴。底层只允许精确PRAD或这一包一次。默认旧适配器dry-run模拟通过；5项mock验证错误起点零发送和未确认结果仅一次发送、不重发。已经请求该新单轴动作的现场确认，尚未收到，未运行--execute。当前跟踪暂停，软件修改不等于已验证实际提速。

持续修改仅该运行时、相关测试、指令合集、报告与交接书。前后备份位于本地D:\Agent\restore-backups\tracking-yaw-before-20261008和板端restore_backups/tracking-yaw-before-*.tar.gz；原哈希tracking-yaw-original-20261008.json，部署摘要tracking-yaw-deployed-20261008.json。下步先经现场确认完成0号执行时间诊断，再决定是否仅调增益已足够或需要进一步检查控制板/底座通道。

### 第59节执行补充：单次底座诊断通过，新左右增益已启动

用户确认底座路径安全并授权一次单轴检查。只执行tracking-base-diagnostic-20261008.py --execute一次，BEFORE=[1238,1910,1968,952,1500,1112]，唯一实际包#000P1298T0300!，AFTER=[1298,1910,1968,952,1500,1112]，ok=true/simulated=false；其他轴完全相同。审计1个运动尝试、12条PRAD，无重发，无夹爪或初始化。日志restore_backups/tracking-base-diagnostic-real-20261008.log与tracking-base-diagnostic-audit-20261008.json。

这证明0号能够响应这一条命令，不能宣称舵机损坏，也不能宣称单独证实100ms时长问题：本次同时改变了执行时间和打包方式（单轴裸包，对照旧追踪含固定004的多轴包）。没有写固件、偏移/零点、供电设置或额外补偿。旧末动作未确认后已由本次新的现场授权检查取得准确当前反馈，沿用用户仍有效的持续追踪授权及本次提速需求，从当前姿态用原启动器启动新版yaw增益，不再初始化。

新shell PID8766、Python PID8772，目录debug_logs/track-window-20261008-190748/，控制台restore_backups/tracking-yaw-real-20261008.log。初次检查NoMachine图像持续更新，仅sofa/diningtable等检测，没有bottle，TRACK_HOLD=no matching target detection，尚无TRACK_STREAM_WRITE。已请求用户将瓶子完整入镜并左右移动做实际验证；软件参数已生效，但左右实际速度和过冲尚未验证，不能用单轴到位或软件测试替代此性能结论。

用户随后回复瓶子已入镜。当前新版事件已记录61次TRACK_STREAM_WRITE、28次自动重锁，无TRACK_IO_FAULT，图像持续更新；出现bottle框，0号反馈从新起点1298变化到约1577，确实在执行左右跟随。近期0号目标1552后回读可到1552、目标1577后可到1577；但随后1592/1605/1624/1637等目标的运动中回读仍约1577，提示部分指令与反馈存在滞后，不能只凭源代码增益翻倍宣称机械转速翻倍。当前保留原时效、完整回读与限位检查，未进一步修改打包/固件/偏移或延长追踪时长参数；程序继续运行供用户观察实际效果。下一步如仍不够快，优先对比同一打包方式的执行时长与真实位移，新的单轴动作需新现场确认，不能重复本次已完成诊断授权。

## 60. 2026-10-08 上下与左右统一为现有程序最快速度档

用户要求上下/左右设置为理论最快且不产生BUG。检查实际参数校验边界：控制更新上限14Hz、连续模式插值下限100ms、每轮修正上限60PWM；不存在可证明安全的无限大增益或由参数直接推算的硬件极速。本次保留两轴当前0.6 PWM/像素比例增益和18像素死区，只把连续模式pitch_max_pwm_step由min(30,所选上限)改为所选track_max_pwm_step，默认从30升至60；yaw原已60。大偏差两轴均可饱和60，近中心自动减小修正。保留最新帧、完整六轴回读、单个IO任务、限位、004=1500、005已打开1112等原检查，不改识别/其他动作模式/标定/固件/依赖。不声称零BUG或已经达到物理最高速度。

最小修改：arm_grasp_pipeline/tools/d435_yolo_grasp.py（连续模式上下步幅沿用CLI上限）；scripts/run_bottle_tracking.sh（启动提示标注双轴60PWM/14Hz/100ms）；arm_grasp_pipeline/tests/test_visual_tracking_debug.py（默认上下60断言及真实配置下两轴方向、饱和、死区和用户自选10/30/60上限测试）。指令合集第4项更新当前参数；报告和交接书记录现场状态，旧历史保留。

修改前本地六文件备份D:\Agent\restore-backups\tracking-fast-before-20261008，板端项目外restore_backups/tracking-fast-before-20261008-*.tar.gz；原哈希tracking-fast-original-20261008.json，候选ZIP tracking-fast-candidate-20261008.zip，部署哈希tracking-fast-deployed-20261008.json。保留未提交修改及原冻结基线，仅部署经对照确认的候选，不覆盖无关代码。

隔离目录restore_backups/tracking-fast-staging-20261008/rk3588_ai/arm_grasp_pipeline，全局serial.Serial禁止物理串口，test_tracking_pitch/test_visual_tracking_debug/test_tracking_streaming共67项通过（1.576秒），语法检查和bash -n通过；日志restore_backups/tracking-fast-tests-20261008.log，标记FAST_VERIFY_DONE_NO_PHYSICAL_SERIAL。没有使用测试去驱动真实机械臂。

旧追踪PID8772通过SIGINT正常退出，SUMMARY ok=true/operator interrupted/hold last pose，不发PDST。停止后独占串口只允许精确PRAD，新完整六轴[1338,1912,1968,993,1500,1112]通过原状态检查，保存restore_backups/tracking-fast-start-readonly-20261008.json；没有重新初始化或额外单轴诊断。沿用仍有效的持续追踪现场授权和本次双轴提速要求，用原启动器从当前姿态继续，shell PID9179、Python PID9185，目录debug_logs/track-window-20261008-192044/，控制台restore_backups/tracking-fast-real-20261008.log。NoMachine/OpenCV图像持续更新，最初120帧没有识别到bottle，事件仅no matching target detection，尚无运动写入；软件已部署并启动，双轴实际跟随速度/过冲尚未验证，不能以67项软件测试代替此性能结论。

下一步由现场把瓶子完整放入当前画面，观察CTRL实际频率及上下/左右响应。既有0号部分反馈滞后仍未证实根因：先看新日志和实际效果，再考虑同一打包方式不同插值时长的单轴检查，不能复用已经执行完的单次诊断授权。新上限不突破舵机、串口回读、新帧或稳定识别的速度限制；故障暂停继续保留。程序保持运行，不启动第二个相机/串口程序。

第60节启动后复核：PID9185仍在，图像已更新至frame3600，latest_debug.jpg距检查0.63秒；无Traceback、TRACK_IO_FAULT、CAMERA_RESTART或退出SUMMARY。全程仍no_target，只有1条TRACK_HOLD事件，0条TRACK_STREAM_WRITE；因此未把新设置的实际上/下、左/右速度或稳定性记成通过。三份文档与三份源码/测试已同步两端，板端6文件部署哈希核对通过；本地git diff --check通过。

## 61. 2026-10-10 手动舵机工具六轴 `null` 诊断

用户报告 `arm_servo_tune.py` 无法驱动机械臂且电机读取为 `null`。现场只做静态检查和只读查询，没有发送真实运动命令。发现手动工具 PID 4448 从正确目录、项目 Python 环境启动，`ROBOT_DRY_RUN` 未设置，并独占 `/dev/ttyUSB0`；正常 SIGINT 退出工具后端口释放，没有发送 PDST 或恢复动作。

设备与主机侧正常：`/dev/ttyUSB0` 权限 0660、用户属于 dialout，稳定的 by-id 为 `usb-1a86_USB_Serial-if00-port0`；`lsusb` 为 CH340 1a86:7523，USB runtime active/control on，启动后没有 CH340 断开或 reset 日志。板端工具与本地 SHA-256 均为 `8d8e8423c6eac218a94c4f4228b329b6297ed6f291754d1f14696d3ae9883010`。串口配置为 115200、8N1、无硬件/软件流控；dry-run 对旧观察姿态正确生成 `{#000P1500T5000!...#005P1112T5000!}`，因此未发现端口名、波特率、参数解析或命令打包错误。

端口无人占用后，用项目 pyserial 独占打开串口，仅白名单发送 `#000PRAD!`～`#005PRAD!`，连续3轮共18次。每次9字节均由内核接受写入，但所有查询收到的原始字节数均为0，所以工具把六轴显示为 `null` 的行为符合代码：`read_positions()` 在0.8秒内找不到对应 `#xxxPdddd!` 就返回 `None`，JSON显示为null。这不是单轴数值越界、JSON错误或正则解析丢包；当前是整个下游链路无任何回复。

现有证据将故障定位到CH340之后，仍不能仅靠软件区分机械臂控制板/舵机电源未上电、控制板未运行、CH340到控制板TX/RX/GND接线故障，或控制板到舵机总线故障。CH340在线不证明这些环节正常，也没有板端传感器能测到机械臂独立供电。由于真实动作包同样经此链路发送，零回包与机械臂完全不动一致。当前不要继续用 `set` 试错；先现场确认控制板及舵机供电和指示灯、共地及TX/RX连接，修复后先运行 `read 0-5`，只有六轴均返回500～2500的真实数字才进行新的现场动作确认。

持久修改仅在指令合集第7项增加上述 `null` 含义和停止条件，并记录本节；没有修改舵机脚本、协议、点位、标定或限位。修改前备份位于本地 `D:\Agent\restore-backups\manual-servo-null-before-20261010` 和板端项目外备份。

## 62. 2026-10-10 视觉绿框不恢复和有框不动作的分别诊断

用户报告当前瓶子无绿框，即使有绿框也不动作。实际运行PID5555，目录debug_logs/track-window-20261010-194727/，原连续track/14Hz/60PWM参数。画面和图像持续更新，事件无TRACK_STREAM_WRITE。开始的完整状态查询被Servo001反馈2302～2309超出旧允许[767,2233]拒绝，随后多次PRAD缺003/004/005；不能把这轮不动作归因为YOLO或单一供电问题。前一运行191527也存在目标过期后的保持记录，应区分运行目录。

确认一处软件问题：visual_tracking_debug.py在fault_reason时提前continue，自动重新锁定分支不会执行。即使后来有明确bottle候选，旧锁已经过期也持续track_switched/reset is required，绿框无法恢复。先新增两项隔离模拟验证，旧源码均失败（reset调用0次），记录restore_backups/tracking-io-relock-20261010/reproduce.log。最小修复是串口故障期间允许明确目标的视觉自动重锁，保持fault_reason、rearm_required和无运动状态；不清除串口错误、不放宽限位、不绕过运动结果未确认后的R要求。手动R原有行为保留，多瓶歧义仍暂停，YOLO模型和速度参数不改。

隔离验证使用项目Python，serial.Serial全局禁止物理串口；tracking_pitch/visual_tracking_debug/tracking_streaming共69项通过（1.370秒），PHYSICAL_SERIAL_CALLS=0，源码/测试语法检查通过。日志restore_backups/tracking-io-relock-20261010/verify.log。新增验证覆盖永久通信失败时恢复视觉锁但零动作，以及视觉重锁不自动放行此前未确认动作；原完整回读、时效、限位及正常恢复测试仍通过。本地git diff --check通过。

正常SIGINT停止旧PID5555后，独占串口正序/倒序各六条精确PRAD，0运动，实际均完整[1500,2304,2450,910,1500,1112]，原始证据restore_backups/tracking-io-relock-20261010/raw-prad.json。再用未经修改的arm_servo_tune.py --read 0-5，原0.8秒时限亦完整相同。说明本次检查时缺轴已恢复，不能继续表述为当前仍全无回包，也不能证明间歇通信故障永久解决。001依然2304>2233，姿态为手动检索点而非旧桌面观察点，是此时明确的控制阻塞。部署前一处手工抄录原哈希多一个字符导致检查退出，未覆盖文件；对照完整正确哈希后两候选部署完成，没有修改固件/零点/点位/限位。

修改前五文件备份：本地D:\Agent\restore-backups\tracking-io-relock-before-20261010，板端restore_backups/tracking-io-relock-20261010/before.tar.gz。持久修改visual_tracking_debug.py、tests/test_visual_tracking_debug.py、指令合集、报告和交接书。沿用正在运行的持续追踪范围，从当前姿态用原启动器加载修复，保留NoMachine显示；已知超限时只读查询/视觉重锁，不能发送追踪动作。未初始化、接近或闭爪。下一步恢复旧观察姿态[1500,1909,1968,620,1500,1112]/5000ms需要新的现场路径确认，既往单次恢复授权已执行结束，未自动复用；恢复后必须重新确认完整反馈，避免同时运行手动和追踪工具。

第62节实机显示复核：新shell PID6249、Python PID6255，目录debug_logs/track-window-20261010-195745/，控制台restore_backups/tracking-io-relock-20261010/runtime.log。frame5起tracking=true/motion_allowed=true，视觉目标稳定，绿框可绘制，调试图距检查0.39秒；此时目标未再次过期，没有实机TRACK_REACQUIRE事件，故障期间过期重锁分支的验证依据为上述两项模拟，不能冒称已在现场再次触发。控制侧已有5次PRAD缺000～005故障，0条TRACK_STREAM_WRITE；独占手动查询曾完整，重启后又丢全轴，属于间歇通信，恢复原因仍未知。不能宣称机械臂实际跟随已恢复，也不能只由静态正确参数认定一定硬件故障；先检查下游供电、TTL/总线连接和控制板运行，再取得新的完整PRAD、核对姿态并确认恢复动作。现有窗口继续显示及只读重试，不开启第二个串口/相机程序。

## 63. 2026-10-10 接线后回读恢复，等待旧观察姿态恢复确认

用户回复“现在连好线了”。重新查看PID6255运行，最近错误已变成Servo001反馈2306～2309超出[767,2233]，仍无TRACK_STREAM_WRITE。正常SIGINT退出以独占查询；中断恰在RKNN推理期间，日志为KeyboardInterrupt/inference returned None/exit2，属于这次主动退出，不是相机再次自行掉线；commands_executed=0，保持姿态，不发PDST。

使用未经修改的arm_servo_tune.open_serial/read_positions及原0.8秒时限，连续3轮、共18条PRAD均完整，耗时约0.803/0.799/0.795秒。新真实状态为[1500,2307,2450,1500,1500,1500]、[1500,2305,2450,1500,1500,1500]、同前。当前003/005已不同于前节910/1112，不复用旧快照；未发送运动，不能据此认定姿态改变由代理造成。证据restore_backups/tracking-io-relock-20261010/after-rewire-prad.json。本次查询通信恢复，但仍未证明长期稳定；001超限，005不是旧开爪1112，不能直接启动真实追踪绕过检查。

已在ROBOT_DRY_RUN=1模拟旧工具的完整恢复包[1500,1909,1968,620,1500,1112]/5000ms，命令生成正常、物理串口未打开。下一动作拟一次恢复旧观察姿态并打开空夹爪，取得新完整回读后再用原脚本持续跟随bottle（仅000/003，上限14Hz/60PWM，004保持1500，不接近、不闭爪）。恢复会真实改变001/002/003和夹爪；用户本轮仅确认接线，尚未确认恢复路径安全或授权这次恢复，按最初硬件安全要求等待新现场确认，不复用已结束的单次恢复授权。当前追踪已退出、串口空闲，未启动另一真实运动程序。

本轮源码不改；69项已通过的视觉重锁修复继续保留，仅更新本报告和交接书现场状态。文档修改前备份：本地D:\Agent\restore-backups\tracking-after-rewire-20261010，板端restore_backups/tracking-after-rewire-20261010。下一次执行前重新读取实际六轴，不能直接以本节状态当作永久起点。

### 第63节执行补充：本轮恢复授权收到，已恢复真实追踪

用户对上述具体恢复及持续追踪确认回复“尝试”，随后回复瓶子“已经放入”，在已说明的范围执行，没有再次扩大动作。复用工程外旧一次性恢复审计入口，只复制到restore_backups/restore-tracking-rewired-20261010.py，机械修改预期新起点为[1500,2305,2450,1500,1500,1500]和日志前缀；原恢复目标/5000ms、一包仅一次、精确六轴PRAD白名单、后续仅000/003及固定004=1500/100ms、禁止闭爪/抬升/PDST全部保留。语法及默认PLAN_ONLY（hardware_opened=false）通过，原正式追踪源码和69项修复测试不再修改。

执行一次--execute，运行PID6898，目录debug_logs/restore-tracking-rewired-20261010-201029/，控制台restore_backups/restore-tracking-rewired-real-20261010.log。新完整起点[1500,2306,2450,1500,1500,1500]通过原20PWM起点检查；恢复一次后完整回读[1500,1918,1983,620,1500,1112]按旧到位门槛通过，005已打开。随后启动原持续bottle追踪，14Hz上限、双轴60PWM、100ms插值，NoMachine显示，不再次初始化、不接近或闭爪。

用户将瓶子入镜后，事件已确认59条TRACK_STREAM_WRITE、5次自动重锁，TRACK_IO_FAULT为0；目标bottle置信度约0.87，深度约0.278m，绿色稳定锁定。实际反馈由恢复状态变化到约[1458,1913,1968,723,1500,1112]，说明两追踪轴反馈已变化，未只恢复绿框。该次检查YOLO约11.7FPS、CTRL约3.9Hz，真实更新仍受识别/新帧及IO限制，不能把14Hz上限当作当前实际频率。0号连续目标1398时部分回读仍1458，运动中控制器PWM反馈不等于物理编码器测速，既有短时执行/反馈滞后尚未定量解决，不宣称所有运动包都到位或硬件速度已达极限。

本轮检查底层审计已有61个运动尝试（一次恢复、随后追踪，包括检查瞬间在途包），只允许上述范围，没有额外夹爪/抬升/PDST。持续运行，不自动定时结束，Q/Esc/Ctrl+C退出；避免再开手动工具或第二个相机。此处已更新前文“尚未收到授权”的阶段状态，单次恢复已执行完，持续追踪仍沿用当前确认，下一次额外恢复或诊断需要新现场确认。当前状态以本节执行补充及新日志为准，不能再将001越界或缺轴的历史快照当作当前阻塞。

## 64. 2026-10-10 继续手工距离连续抓取，先重新核对通信和起点

用户要求继续完成一直停在中间变形姿态的连续抓取。实际核对时，第 63 节的追踪 PID 6898 仍在运行，最新完整回读约 `[1321,1914,1968,597,1500,1112]`、阶段 ALIGNED。核对准确参数、工程外审计入口及正常退出保持姿态的代码后，仅 SIGINT 已确认的进程，释放串口和相机，未发送 PDST、初始化或夹爪动作；原已接受追踪源码及最新视觉重锁/速度修改全部保留。没有将 10 月 3 日冻结摘要当作回滚依据。

20:19 独占串口、底层只放行精确六轴 PRAD，三组新完整快照为 `[1321,1913,1968,597,1500,1112]`、`[1321,1914,1968,597,1500,1112]`、同前，18 条 PRAD、0 运动。证据 `restore_backups/manual-distance-continue-20261010/start-prad.json`。这次静止检查未复现 10 月 7 日的 003～005 缺轴，不能继续把历史缺轴状态当作现在的状态，也不能证明接近时通信已永久稳定。当前是追踪姿态，不是手工检索起点。

抓取入口 SHA `fe872fdad2d7fd394d333be21210133db9e5348cd21d8c438632ef3079c2356a`、测试 SHA `5cdfb79430d7e8efa782037808fadfa94ec690c9e7190607bf111d715425bdb8`、公共适配器 SHA `2ba29f533cb9782800001371e9daabd2946678df6cf63d97d738a28b4ba81b12`、专用距离表和启动器两端均一致。没有发现新的动作源码故障，不猜测放宽门限、不修改公共适配器、点位、零点或固件。保存当前追踪相关文件哈希 `current-tracking-baseline.json`，以本轮已接受版本核对后续不变，而非要求这些文件回到旧冻结字节。

原 18 项回归全部通过（.090 秒），`PHYSICAL_SERIAL_OPEN_CALLS=0`，日志 `manual-distance-continue-20261010/unit-tests.log`。准备工程外 `restore_backups/manual-distance-55-continue-20261010.py`，默认仅无硬件模拟；新完整回读核对当前 `[1321,1914,1968,597,1500,1112]` 后，经本轮具体路径授权才按现有各轴时长恢复检索 `[1500,2299,2450,910,1500,1112]`、整段等待 5 秒，随后运行原 5.5 cm 全流程。理想当前值对应 000=2380 ms、003=4160 ms，其余恢复轴保持 5000 ms；时间仍按执行前真实回读计算。最近必经、四段接近候选 `[1500,748,2033,2112,1500,1112]`、闭爪 1700、倒序回最近、抓回检索夹紧均保留；无总流程上限，最大 12 个依次匹配的运动包，未知/重复/额外包或 PDST 拒绝，失败停住、不重试。

同一新审计入口 5 个模拟用例通过：完整 12 段、错误起点零运动、恢复未到位阻止后续、最近变形通信异常停止不重发、默认禁止物理串口。日志 `manual-distance-continue-20261010/audit-tests.log`。这些运动数量属于串口替身，不是真实动作；5.5 cm 仍为未实测的插值候选。已提出本轮恢复及完整抓取/抓回的现场安全确认；确认前只做上述 18 条真实 PRAD，没有新恢复、接近、闭爪或抓回。文档修改前两端均做时间戳备份，普通公开入口仍不自动恢复未知起点。

### 第64节执行补充：首次中间距离实机夹住，抓回首段未通过

用户明确确认“现场安全，授权一次完整抓取并抓回”。核对审计入口、串口空闲、八文件部署摘要和本轮 23 个追踪文件哈希均一致后，只执行一次 `manual-distance-55-continue-20261010.py --execute`。实机目录 `debug_logs/manual-distance-55-continue-real-20261010-203423/`；全过程 8 个实际运动包、108 条 PRAD，7 段通过严格确认，未设总流程时限，没有动作重发或 PDST。

恢复检索、必经最近变形、四段伸近和闭爪均通过完整六轴检查。闭爪后新完整回读 `[1500,736,2033,2112,1500,1700]`。这次不再停在中间变形姿态，也没有复现旧 003～005 缺轴。第 8 包为第一段倒序抓回，目标 `[1500,761,2125,2184,1500,1700]`，001 使用按新回读计算的 320 ms；完整回读 `[1500,740,2125,2169,1500,1700]`，001 偏差 21 PWM 超过原 20 PWM 容差，立即停止，后三段退回和最终检索抓回未执行。未把“只超过 1 PWM”当作放宽检查的理由。

用户随后明确回复“夹住了”，据此记录 **本次实际夹持已现场确认，完整抓回未完成**。独立记录 `operator-verification.json` 保留此用户观测；原机器 `summary.json` 的失败、未确认夹持字段保留，避免篡改原始结果。该确认只覆盖此次夹住，不代表所有 0～10.5 cm 插值点均验证，也没有准确厘米位置/保持力/滑落或完整抓回的新测量。

停止后仅发 36 条精确 PRAD，六组新完整回读均为 `[1500,740,2125,2167～2168,1500,1700]`，001 持续 740，不能通过额外等待消除偏差。原始回包与数值一致，证据 `post-stop-prad.json`；没有用发出的 761 代替真实 740，也未拼接不同轮次。现有证据不能区分真实肩部未到位与控制器反馈/偏移或插值问题，不证明硬件损坏。当前夹爪闭合并保持，不能直接重跑要求检索开爪起点的公开命令或重启纯追踪。

准备工程外 `restore_backups/manual-distance-shoulder-return-probe-20261010.py`：默认只展示计划，不打开设备；新完整当前起点检查通过后，另获现场确认才允许仅一次 `#001P0761T0200!`，其余轴不发运动，夹爪保持 1700；随后三组六轴只读，不继续退回、不松爪、不自动重试。用于核对同一肩部目标的短时响应，不能视作新标定或已经修复完整脚本。夹瓶会随肩部动作发生位移，须确认持瓶路径、电源/信号线和现场急停。之前的完整运行已因检查失败结束，不能复用其单次授权。

本次实机原始证据另归档 `restore_backups/manual-distance-continue-20261010/real-trial-203423-evidence.tar.gz`。软件主流程、门限、固件、零点、公共适配器、已有视觉追踪均不改；持久修改仅补充实机结果。补充前本地备份 `restore-backups/manual-grasp-observed-before-20261010-203821`，板端同任务目录保存时间戳文档备份。

### 第64节肩部单步诊断补充：缩短时间未消除回读偏差

该工程外诊断已通过完整模拟、错误起点零运动、起点缺轴零运动、默认不打开串口四个检查，物理串口调用为 0，日志 `manual-distance-continue-20261010/shoulder-probe-tests.json`。用户另行明确回复“现场安全，授权一次肩部诊断”。文件哈希核对后执行一次，目录 `debug_logs/manual-shoulder-return-probe-20261010-204016/`；新完整起点 `[1500,740,2125,2167,1500,1700]` 通过严格起点检查，仅发 `#001P0761T0200!`，24 条 PRAD，1 条运动，无其余轴调整、重发、松爪或继续抓回。

随后三组新完整回读为 `[1500,740,2125,2169,1500,1700]`、`[1500,741,2125,2167,1500,1700]`、`[1500,740,2125,2167,1500,1700]`。诊断摘要 `ok=true` 只表示完成采集，不是 001 到位或抓回成功；001 未明确到 761，不能挑其中 741 恰落在 20 PWM 容差边界的一组掩盖其余持续偏差，也不能用短时测试宣称时序修复已经足够。继续保持闭爪、停止新运动，需现场观察此小步是否实际移动，以区分反馈与物理状态；该诊断的单次授权已执行完。

用户对诊断后的现场情况回复“仍然夹主”（按上下文记录为仍然夹住）。据此新增确认：短时肩部诊断后瓶子仍被夹住。该回复没有说明肩部或瓶子是否实际移动，因此不推断 001 已到位、反馈正常或可以继续抓回；已单独询问实际移动观察，当前无新增运动授权，继续保持姿态。

用户随后对该单步诊断是否实际移动回复“当时没看清”。记录为实际肩部动作未确认，不重复要求回忆、不推断未动作或已到位。静态复核手动入口与公共适配器未发现 001 编号/目标值打包偏差，实际审计为目标 761；本地官方及自研旧控制器源码不能证明当前实板固件与 PRAD 反馈实现相同，不能据旧插值或偏移逻辑判定根因。本次补充没有打开相机/串口或发送任何新运动；瓶子仍夹住的现场确认保留，完整抓回尚未完成。

## 65. 2026-10-10 已恢复检索并开爪，动作后六轴反馈再次中断

用户要求恢复初始状态以便测试，明确选择“瓶子已取下／支撑，整臂回检索姿态并开爪”。先独占串口仅查询 18 条精确 PRAD，新完整状态 `[1500,740,2125,2168～2169,1500,1700]`。准备工程外 `manual-distance-restore-search-open-20261010.py`，仅三段：只给 005 开爪至 1112，再到最近变形，最后回检索；每段等待 5 秒，小变化沿用当前独立入口的各轴时间。完整模拟、错误起点零运动、中途未到位停止、默认禁止物理串口四个检查通过，没有修改正式抓取或追踪源码。

用户本轮明确授权“现场安全，授权一次开爪并恢复检索姿态”后执行一次，目录 `debug_logs/manual-restore-search-open-real-20261010-205524/`。第一段仅 `#005P1112T5000!`，完整六轴回读确认开爪。第二段最近变形目标 `[1500,800,2400,2400,1500,1112]`，各轴时间为 `[5000,780,3660,3100,5000,5000]`；反馈 `[1500,778,2400,2380,1500,1112]`，001 偏差 22 PWM 超过原 20 PWM 容差，停止，未发第三段。审计 2 条运动、24 条 PRAD，无重发、PDST 或额外闭爪。

停止后另做 18 条只读查询，三组完整状态分别为 `[1500,781,2400,2381,1500,1112]`、`[1500,781,2400,2382,1500,1112]`、`[1500,780,2400,2381,1500,1112]`，均落入原最近姿态容差。此新观测记录在 `post-stop-prad.json`，不修改先前失败结果，也不自动继续原中断流程。新工程外 `manual-distance-search-recovery-20261010.py` 仅允许从新起点约 `[1500,781,2400,2382,1500,1112]` 一次回检索、不重复最近变形；同样四个硬件隔离检查通过。默认无硬件模拟，真实起点仍需新完整回读。

用户另行明确授权“现场安全，授权一次恢复检索姿态”，执行一次，目录 `debug_logs/manual-search-recovery-real-20261010-205808/`。新起点 `[1500,780,2400,2380,1500,1112]` 通过严格检查，只发目标检索 `[1500,2299,2450,910,1500,1112]` 一包，其中 002 使用 660 ms，其余轴 5000 ms；随后三次六轴 PRAD 均无回复，软件按规则停止。此轮 1 条运动、24 条 PRAD，没有重发。之后再独占仅查询 18 条精确 PRAD，六轴仍均无收到字节，保存该目录 `post-stop-prad.json`。

用户随后现场确认“已经恢复，夹爪打开，任然亮”，独立记录 `operator-verification.json`：**实物已回检索并开爪、指示灯亮；当前完整六轴反馈未恢复**。现场观测不替代 PRAD，不篡改机器失败摘要，也不证明间歇反馈故障已解决。不能把最后发出的六轴目标当成新的实测值；当前勿直接运行真实抓取或纯追踪。下一次测试先用公开只读 `bash ~/rk3588_ai/scripts/run_manual_distance_grasp.sh --check_arm` 取得完整六轴与符合检索起点的确认，再按当次实际路径确认动作；不要反复发送 `set`、自动重启或跳过缺轴检查。

本轮恢复目标已获现场确认完成，但旧“夹住瓶子后完整抓回”的流程仍未验证通过。两次恢复不含抓取、不改点位/零点/标定/限位/固件，23 个当前追踪相关文件继续保持原字节。修改前本地备份 `restore-backups/manual-restore-search-docs-before-20261010-205536`，板端同任务目录有时间戳三文档备份；证据归档 `restore_backups/manual-distance-continue-20261010/restore-search-real-evidence.tar.gz`。

## 66. 2026-10-10 用户新 5.5 cm 测试停在第二段伸近，缺轴后恢复

用户再次自行运行普通抓取后询问为何中途停住。读取最新 `debug_logs/manual-distance-20261010-210415/`，真实距离 5.5 cm，检索起点检查、最近变形及第一段伸近均通过。实际写出 3 个运动包，确认完成 2 段；第二段伸近目标 `[1500,774,2216,2256,1500,1112]`，时长分别 `[1250,40,1220,960,1250,1250]`。动作发送后，000～002 回复 `[1500,763,2216]`，003～005 连续 3 次无回包，停止原因为 `PRAD missing required servo IDs [3,4,5] after 3 attempt(s)`，不是此前 001 到位偏差或总流程时限。没有执行剩余两段伸近、闭爪或抓回。

代理未新增运动。确认串口空闲后，只放行精确六轴 PRAD，正序、倒序各一次，共 12 条查询、0 运动，均恢复完整 `[1500,763,2216,2256,1500,1112]`；各原始回包与解析一致，保存在该运行目录带时间戳的 `readonly-diagnosis-*.json`。新完整姿态符合第二段目标原容差，但当前不是检索起点；不修改原失败摘要、不自动续行，不将任一旧半包与新半包拼接。

本次直接阻塞是运动后间歇缺轴；查询后来恢复，不能称当前仍缺轴，也不能证明后续运动不会再中断。实际固件、下游反馈、电源与接线根因尚未定位，不把“指示灯亮”“程序命令已发送”或一次只读恢复当作控制器长期正常。保留严格完整回读、原容差和失败停止，不为了让演示走完跳过 003～005。当前应从新完整状态确定下一动作；普通 `--execute` 仍要求检索开爪起点，不能直接重跑。软件主流程和追踪源码均不改，仅补充本次日志结论。

## 67. 2026-10-11 外部 USB 相机已验证，当前直立姿态待恢复

用户提供 Windows USB 相机交接，要求用真实画面继续昨日抓取调试。重新枚举确认 `USB2.0 PC CAMERA`（1908:2310）和 `Integrated Camera`（5986:118A）均在线，按目标名称和 USB 路径绑定同一 DirectShow moniker，未使用固定 OpenCV 相机索引。真实样张已查看，机械臂位于画面左侧并整体直立，符合用户描述；画面没有提供完整基座区域或可用于三维抓取的标定。

新增独立 Windows 观察入口 `tools/usb-arm-observer/preview.ps1` 与 `observer.py`，实时图像显示使用 OpenCV；不发送串口或机械臂指令，不替换 RealSense，也不接入或修改原 YOLO 追踪。采集依赖安装在工程外 `D:\Agent\restore-backups\usb-camera-runtime-20261011\deps`。同一真实采集源供预览、首末样张和每两秒更新的 `latest.jpg` 使用，不逐帧存图、不静默回退内置摄像头。不存在的 VID/PID 已实测报错、0 帧；尚未实际拔插验证超时分支。

20:40～20:41 持续验证取得 925 个有效帧，帧时间跨度 31.000 秒，640×480，实测约 29.806 FPS。证据 `D:\Agent\restore-backups\usb-arm-view-20261011-validation\`，包含 `usb_camera_sample.jpg`、`last.jpg`、`device.json`、`summary.json`、`frame_times.json`。当前默认 YUY2 格式；其他枚举尺寸未逐一采集验证，驱动/库返回的 min/max 帧率标签倒置，保留原始数据。软件未镜像，已处理 DIB 行方向，驱动镜像状态未核实。该相机只是外部实物观察工具，不替代 PRAD 或提供深度，也没有向香橙派发布网络视频流。

香橙派重新 SSH 在线，D435、CH340 和 `/dev/ttyUSB0` 存在，串口未见占用。23 个当前追踪冻结文件及八文件部署摘要全部一致。先六条、后十八条精确 PRAD 均无运动；后三组当前完整原始状态为 `[1500,1502～1503,1500,1500,1500,1500]`，完整回包保存在 `~/restore_backups/usb-arm-observer-20261011/current-prad.json`。这是新直立状态，不是检索姿态，也不是昨日停止姿态；不能直接运行普通抓取或自动恢复旧点位。

昨日用户确认舵机等硬件正常后，已进行软件反馈对照：原适配器与增加 50 ms 查询间隔共 36 条只读查询，均缺 003～005；缓冲读取与直接阻塞读取共 24 条查询也均缺同三轴，缺轴原始收到字节为空；原未修改手动工具六条查询同样缺三轴。这些证据在 `~/restore_backups/manual-query-pacing-20261010/` 的 `readonly-comparison.json`、`readonly-receive-comparison.json`、`original-manual-tool-read.json`，当时 33 项相关测试通过，物理串口禁止打开。不能把只增加查询间隔当作已证明修复，也不能由旧源码认定实板固件或硬件损坏。今日静止回读正常不证明运动后故障已经解决；原容差和停止规则继续保留。

准备工程外单次恢复 `~/restore_backups/usb-arm-observer-20261011/restore-search-from-upright-20261011.py`，默认只模拟；起点必须为本轮新完整直立状态，一次 5 秒回检索 `[1500,2299,2450,910,1500,1112]`。底层只允许已知 PRAD 与精确一次恢复包，不接近、闭爪或抓回。四项隔离验证通过：正常恢复、错误起点零运动、缺轴起点零运动、到位失败后停止；物理串口调用均 0。已提出本轮现场安全确认，收到前不执行；本节记录时真实运动为 0。相机采集已验证，连续抓取与完整抓回仍未新验证成功。

## 68. 2026-10-11 组合恢复失败、单轴恢复通过，抓取单轴发送候选

用户本轮明确授权一次恢复检索并开爪。重新核对串口空闲、23 个追踪文件与八文件摘要，默认只模拟的工程外恢复已通过四个隔离用例后，执行一次。日志 `debug_logs/manual-upright-search-real-20261011-204918/`；发送前六轴 `[1500,1503,1500,1500,1500,1500]`。实际一次 92 字节组合包 `{#000P1500T5000!#001P2299T5000!#002P2450T5000!#003P0910T5000!#004P1500T5000!#005P1112T5000!}`，24 条 PRAD，0 重发或额外运动。之后 003～005 三次无回复，停止；部分原始回读仅 `[1500,2310,2450]`。相机看到整臂发生折叠，不能称六轴检索恢复完成。

停止后仅 12 条精确 PRAD，正序、倒序各一轮，重新得到完整 `[1500,2308～2309,2450,1500,1500,1500]`。003 和 005 均仍为初始 1500，明显不同于目标 910/1112；不能将问题只解释为查询超时，也不能用已发目标冒充实测。用户调整相机后明确回复“已调整，但姿态或开爪不符合”，独立记录 `operator-verification.json`；原失败摘要保留。Windows 证据 `restore-backups/usb-arm-observer-20261011/restore-real-camera/` 保存约每两秒一次的 20 张新相机观测与采集时刻，不是逐帧存图，原相机持续采集。

用户分别另行授权两个单次诊断，均先验证四个隔离用例、核对新完整起点与入口哈希：

- `manual-gripper-open-probe-real-20261011-205447/`：只发 `#005P1112T1800!`，其他轴不调整；1 条运动、12 条 PRAD，随后完整 `[1500,2309,2450,1500,1500,1112]`，005 确认到位，相机可见夹指变化。
- `manual-wrist-search-probe-real-20261011-205735/`：只发 `#003P0910T5000!`，夹爪保持 1112；1 条运动、12 条 PRAD，完整 `[1500,2309,2450,926,1500,1112]`，003 在原 20 PWM 容差内，相机可见腕部转动。摘要的 `final_pwms` 为计划值，不替代该实际 926。随后另做 18 条只读 PRAD，三组 `[1500,2308～2310,2450,926～927,1500,1112]` 均通过原检索起点检查。

这两次单轴成功与此前六轴组合包失败形成有效对照，支持准备抓取专用的单轴发送候选，尚不证明根因就是组合包长度、网关缓冲、固件或供电，也不证明后续所有关节均可靠。没有烧录固件、改变标定、零点、硬限位、手眼或原追踪。

仅修改独立 `tools/manual_distance_grasp.py` 中的 `ManualDistanceArmAdapter`：原一段的六轴目标拆为原协议单轴帧，逐轴 000→005 发送，每帧之间 40 ms、每帧发送后 flush；六轴开始时刻最多相差约 0.2 秒，然后仍等待原阶段时间与 0.2 秒 settle。原按实际回读计算各轴 T 的逻辑、必经最近变形、目标点位、倒序抓回、1112/1700、完整六轴检查、原容差与禁止自动重发均不变。PRAD 不拆分或改变时序，公共适配器与原视觉追踪字节保持原样。

部分写入失败必须立即停止后续轴、后续阶段，且结果保留已经完整发出的轴帧，不能在若干关节已开始运动后报告成零运动。`STEP_RESULT` 新增 `attempted_frames`、`sent_frames`、`motion_frame_gap_s`；真实 `command` 按各单轴帧分隔显示，实际线上的数据由审计保存。模拟仍明确标记，不能作为新碰撞路径或物理位置证明。

板端工程外隔离副本 `~/restore_backups/manual-single-frames-20261011/staging/rk3588_ai/` 中，24 项独立抓取测试与 15 项串口回读测试合计 **39 项通过，0 failures、0 errors，物理串口调用 0**。覆盖组合包后半失效的故障替身与单轴结果对照、0/0.1/5.25/5.5/10.5 cm 完整路线、第四轴短写后不继续、原时间等待、PRAD 不改以及非法组合在首字节前拒绝。故障替身仅复现观测模式，不声称证明实板固件实现。首次测试的一项失败来自替身采用公共默认 0.15 秒 settle、断言按本入口 0.2 秒；将替身配置为本入口实际 0.2 秒后完整重跑通过，原失败日志单独保留，生产 settle 未改。

单次审计入口 `~/restore_backups/manual-single-frames-20261011/authorized-single-frame-grasp.py` 默认模拟，真实模式只允许当前正式主流程的固定 5.5 cm 路线；从新检索起点开始，11 段、最多 66 个指定单轴帧，底层禁止额外运动、组合帧、初始化或 PDST。五个完整审计替身用例通过：真实模式替身全路线 66 帧、错误起点零运动、缺轴起点零运动、第四帧短写后止住、默认不打开物理串口；真实物理串口调用均 0。本节记录时只执行了上述恢复/诊断，没有运行新候选完整抓取。新帧间时序会改变短暂过渡姿态，真实测试需要新的整段现场安全确认，不能复用已结束的单次诊断授权。

修改前本地备份 `restore-backups/manual-single-frames-before-20261011-210110/`，板端 `restore_backups/manual-single-frames-20261011/before-时间戳/` 保存旧源码、测试与文档；逐文件部署，不覆盖配置或通用模块。完整夹瓶抓回仍待现场验证，当前普通启动命令不变。

### 第68节执行补充：逐轴发送未消除伸近后的缺轴

用户另行确认“已摆好并调整相机，现场安全，授权一次完整抓取并抓回”。SSH 断开后先重连，未启动重复动作；21:20:17 只读六轴 `[1500,2310,2450,927,1500,1112]` 符合原检索起点，串口空闲。审计入口核对正式源码哈希后，仅运行一次固定 5.5 cm 全流程，没有总流程上限。目录 `debug_logs/manual-single-frame-trial-real-20261011-212040-557059/`，其中 `pipeline/` 为正式入口日志，外层保存原始串口和精确写入审计。

新起点 `[1500,2309,2450,927,1500,1112]`；第一段最近变形逐轴六帧完整写出，完整回读 `[1500,788,2400,2381,1500,1112]` 通过原容差。第二段为首次伸近，目标 `[1500,787,2308,2328,1500,1112]`，实际帧为 `#000P1500T1250!`、`#001P0787T0020!`、`#002P2308T1220!`、`#003P2328T0720!`、`#004P1500T1250!`、`#005P1112T1250!`；每帧 Serial.write 返回完整 15 字节，帧间 40 ms。随后三轮只读均缺少 003/004/005，最后仅收到 000=1500、001=777、002=2308，立即停止。累计 42 条 PRAD、12 个完整单轴运动帧，确认完成 1 段，没有闭爪、抓回、重发或 PDST。不能把第二段六个目标值当作完整实测状态，也不能将主机写入成功解释为控制板已执行全部六帧。

相机最新图像看到机械臂发生变形，已归档本地 `restore-backups/manual-single-frames-candidate-20261011/trial-camera/`：31 张约两秒一次的真实画面，另有前后图与时间记录。试验期间手进入基座旁活动区域，代理随即发 Ctrl+C；终端表明程序此前已因缺轴自动退出，中断没有触发新动作，不能将缺轴故障写成操作员中断造成。相机画面不替代六轴反馈，也不证明后续路径无碰撞。

停止后公开 `--check_arm` 仍缺 003/004/005（三轮，18 条查询、0 运动），日志 `manual-distance-20261011-212119/`。此次反证说明单轴拆帧不足以恢复连续执行；不能宣称抓取修好，也不能断言舵机硬件损坏。保留候选实际失败证据和严格停止逻辑，不放宽容差、改点位、用已发目标代替回读或绕过检查。原始失败摘要保留，额外观测另存 `observation.json`；工程外归档 `restore_backups/manual-single-frames-20261011/trial-real-212040-evidence.tar.gz`。本轮单次授权已结束，没有自动续行。补充前本地三份文档备份 `restore-backups/manual-single-frames-trial-docs-before-20261011-212248/`。

21:22 另绕过公共适配器直接读取原始串口，底层仅放行精确六轴 PRAD，正序、倒序各一轮，共 12 条查询、0 运动。000/001/002 两轮原始回复均为 `#000P1500!`、`#001P0777!`、`#002P2308!`，003/004/005 的收到字节均为空；每条保留原始 ASCII、hex 和时间，文件 `post-stop-raw-prad.json`。缺轴不是本次 PWM 解析器丢掉有效回复，查询顺序改变也未恢复，但这不能证明控制板的具体故障或当前固件版本。下一步需核对实板型号和所用固件的接收/回复路径，不能根据未证实版本的旧源码直接烧录或继续真实运动。

## 69. 2026-10-11 用户明确当前合并固件，按实际协议只读对照

用户明确指出下位机已烧录 `firmware/cleanscout_combined_controller`，要求以后先读自述文件；旧独立固件不再作为当前实现分析依据。代理补读合并固件 README、`docs/DUAL_UART_PROTOCOL.md`、`docs/VERIFY/combined_dual_uart_controller_verification.md` 及 USART3 主机、UART5 总线、协议、执行器和安全监督源码。验收记录明确记载该合并固件已完成烧录与 verify。约 21:36 实板只读 `@INFO!` 返回 `@INFO:COMBINED:1.0.0:ARM_V2!`，与用户指出的版本标识一致；此响应不代表已进入 ARM_V2，会话只有 HELLO 才启用。Legacy 没有心跳要求，不能据旧独立固件 TIM7 本地 PWM/共享接收缓冲实现判定当前根因，也不采用未经核对的心跳或重刷方案。

首次核对串口由原手动工具 PID 7039 占用，公开检查按原规则拒绝打开，未抢占。读取 cmdline 并核对工具正常退出不会发运动后，准备对该准确 PID 正常中断；实际再次核对时 PID 已退出，未发送信号、未停止其他进程。随后独占执行 9 条只读信息/诊断/PRAD，白名单只允许 `@INFO!`、`@DIAG!` 和精确六轴 PRAD；没有 HELLO/PING、初始化、运动或 PDST。实测 000/001/002 为 1500/1494/1500，003/004/005 无回包，HOST_OVF=0、BUS_OVF=0、ESTOP=0。六条 PRAD 前后 BUS_TX 129→183（增加 54）、BUS_RX 70→106（增加 36）。证据 `restore_backups/combined-grasp-host-review-20261011/reboot-readonly-info-prad.json`。

直接运行原 `arm_servo_tune.py --read 0-5` 也返回前三轴有效、后三轴 null。用户另提供重启后成功输出 `[1500,1494,1500,1500,1500,1500]`，保留为用户成功观测，不否认、也不当作代理后续时刻的实测。接着导入未经修改的原工具 `open_serial`/`read_positions`/`transact`，正序与倒序各一轮，包装只审计精确已知只读命令；两轮仍缺后三轴。每轮 BUS_TX 增加 54、BUS_RX 增加 36，无缓冲溢出或急停锁存，文件 `official-tool-comparison.json` 包含用户输出、独立各轮结果和原始 TX/RX。没有根据工具最后发出的目标或缓存补齐缺轴。

进一步逐轴在 PRAD 前后读取只读 DIAG：每个 ID 的 BUS_TX 都增加 9；000/001/002 的 BUS_RX 各增加 11，合法主机回复分别为 1500/1495/1500；003/004/005 的 BUS_RX 各只增加 1，主机无合法回复。证据 `per-id-bus-counters.json` 保留每条的原始 DIAG、BUSRAW、计数差和时间。该结果将此次缺失定位到“UART5 未收到完整位置回复”这一观测层：不是抓取总时长限制、上位机漏发后三条 PRAD 或 PWM 解析器漏掉完整数据；不据此认定舵机损坏、某根线故障或固件存在特定坏点。没有足够证据支持再改上位机运动时序、增加心跳、放宽门限或绕过实测反馈。

本轮仅只读采集与记录，抓取源码、点位、固件及已接受追踪均保持不变。新相机画面为重启后的直立姿态，夹爪部分出画；不将旧检索值作为当前起点，也没有自动恢复。将当前固件与先读 README 的要求写入本项目 README 和 AGENTS，避免后续误用历史固件。修改前本地备份 `restore-backups/combined-grasp-host-review-before-20261011-213848/`。完整抓回仍未成功，新的真实运动须先取得新完整六轴和对应现场确认。

## 70. 2026-10-12 通信恢复后的首次抓回偏差：增加受限只读到位确认

用户告知硬件已优化、不再出现缺轴，最新自动运行停在抓取处未抓回。按当前合并固件 README/协议核对，先读实机日志与哈希，未复用昨日运动授权。最近 `debug_logs/manual-distance-20261012-181144/` 为 7 cm：最近变形、五段伸近与 1700 闭爪均通过，7 段确认；第一段回撤目标 `[1500,746,2026,2106,1500,1700]` 已发出，完整回读 `[1500,721,2026,2089,1500,1700]`，001 偏差 25 超过原 20，因此后续四段回撤和最终检索回程未发。此次没有缺轴，也没有总流程时间限制。前一轮 10.5 cm 日志 `manual-distance-20261012-180851/` 在最终伸近 002 偏差 21 时停止，未闭爪；两次结果分别保留。

独占串口仅采集 18 条精确 PRAD、0 运动，新三组完整状态 `[1500,728,2026,2106,1500,1700]`、`[1500,727,2026,2090,1500,1700]`、`[1500,727,2026,2091,1500,1700]` 均符合上一段回撤目标的原严格容差。用户明确回复“仍夹着瓶子”。这些是后来的新状态，不能改写原 001=721 的失败，也不能据数分钟后的合格读数证明 3 秒内一定到位。证据 `restore_backups/manual-return-review-20261012/start-prad.json`；最新真实试验另行归档 `latest-real-trial-181144.tar.gz`。

确认软件行为：公共适配器的 retries 只重试缺轴，位置偏差在第一次完整回读后即返回失败。仅在独立手工抓取入口增加受限确认：已完整写出动作、仅 001～003 位置超差且六轴完整时，最多再给 3 秒只读窗口、约 0.2 秒间隔，必须连续两次新完整回读满足原门槛。不发送任何修正/重发运动，不拼接轮次、不用目标值替代反馈。缺轴、写入异常、000/004 固定轴或 005 严格夹爪偏差不进入该等待；等待期间缺轴、过期或重复快照立即失败。持续超差或仅偶然一次合格仍停止。原 20 PWM、005 的 10 PWM、000/004 精确值、120 PWM 单步、点位、单轴 40 ms 间隔与各轴 T 均未改；公共适配器和原追踪不修改。`STEP_RESULT.arrival_confirmation` 保留初始失败和后续各次实测，不能隐藏首次偏差。

板端工程外 staging 完成 **44 项相关回归，0 failures、0 errors，物理串口调用 0**（29 项独立抓取、15 项串口回读）。新增夹具复现 7 cm 首次回撤 001=721，随后 728/727 两次合格，完成全部 13 段仅 78 个原单轴帧；持续 25 偏差、孤立一次合格、确认中缺轴、夹爪偏差、重复旧快照均阻止新运动。首轮候选测试发现目标字典被直接用于序列比较，已改为按六轴排序的目标值；原失败日志保留 `arrival-tests-first-candidate-error.log`，该首轮没有部署正式代码或发真实运动。随后完整重跑通过，日志 `arrival-tests.log`、`arrival-tests-summary.json`。

已准备工程外 `restore_backups/manual-return-review-20261012/authorized-held-return-7cm.py`，默认硬件隔离模拟，真实需新的单次现场确认。仅从当前符合首段回撤目标的新完整状态开始，保持 1700，运行剩余四段旧回撤，再 5 秒回检索夹紧；不重复失败首段、不再伸近或闭爪、不松爪、不加额外抬升。底层只允许这五段按新回读计算的 30 个单轴帧和精确 PRAD，源码哈希不符、错误/缺轴起点或额外运动均拒绝。六个审计替身用例通过：完整五段、错误起点零运动、缺轴起点零运动、第四帧短写止住、持续偏差仅第一段六帧、默认不打开串口；物理串口调用均 0，记录 `held-return-audit-tests.json`，属于隔离替身而非真实抓回。

修改前本地备份 `restore-backups/manual-arrival-before-20261012-181905/`，板端同任务目录保存时间戳 `before-*.tar.gz`；候选仅逐文件部署。部署前 10 文件摘要与 23 个已接受追踪文件均匹配。Windows 外部 USB 相机当前枚举只有内置摄像头，旧观察图片停在昨日 21:52，不作为当前画面或改用内置相机；本轮实物核实来自用户现场回复。当前完整持瓶抓回尚需实机验证，公开命令不变，不能直接从持瓶姿态重新运行要求检索开爪起点的全流程。

### 第70节实机执行补充：等待后仍持续超差，回程未完成

候选五文件部署、10 文件摘要和 23 个追踪文件复核全部一致后，重新底层仅放行 PRAD，两组新完整起点 `[1500,728,2026,2091,1500,1700]`、`[1500,728,2026,2090,1500,1700]` 通过原首段回撤目标容差。用户对剩余四段回撤及 5 秒检索回程的具体范围明确回复“授权”。仅执行一次工程外持瓶回程，目录 `debug_logs/held-return-7cm-real-20261012-183220-588789/`，无总流程时间上限。

新完整起点 `[1500,728,2026,2090,1500,1700]`。第一段目标 `[1500,760,2120,2180,1500,1700]`，实际六帧各完整 15 字节：000/004/005 T1000、001 T0420、002 T1000、003 T0980，帧间 40 ms。原阶段等待后完整回读 `[1500,736,2120,2163,1500,1700]`，001 偏差 24；只读确认 3 秒内再得到 11 组完整六轴，001 为 736～738，最后 `[1500,737,2120,2164,1500,1700]`，仍超出目标 760 的原 20 PWM 门槛。没有缺轴、动作重发、PDST 或额外闭爪/松爪；只发这一段的 6 帧，累计 84 条 PRAD，确认完成的回程段数为 0，剩余三段回撤和检索回程均未发送。

用户对“是否小幅回收、现在是否仍夹住”回复“是”，按现场回复记录为确有小幅回收且仍夹瓶；不据此推断 001 已到要求的位置，不篡改原失败摘要。独立观测另存 `operator-verification.json`，原始事件、写入和确认序列归档 `restore_backups/manual-return-review-20261012/held-return-real-evidence.tar.gz`。此实机反证说明仅增加短暂到位等待不足以完成当前抓回：持续偏差不属于一次偶然超差，不能宣称完整脚本已修好，也不能据此认定舵机损坏或未经验证地修改回读偏移/容差。

当前仍保持 1700、停止新运动，该次授权已经执行结束。只读确认逻辑与 44 项回归保留，失败会停住而非强行继续。下一步需核对 001 的回读与实际到位关系，再决定有证据的运动时序或反馈处理修复；没有继续盲试时长、补发目标或直接跳过剩余路线。补充前本地三份文档备份 `restore-backups/manual-arrival-real-docs-before-20261012-183402/`，板端部署时再做对应增量备份。

## 71. 2026-10-12 同一肩部目标的独立 1 秒对照，仍未消除反馈偏差

用户要求继续。再次只读核对当前三组完整状态：`[1500,738,2120,2163,1500,1700]`、`[1500,738,2120,2162,1500,1700]`、`[1500,737,2120,2163,1500,1700]`，18 条精确 PRAD、0 运动；原始记录 `restore_backups/shoulder-response-review-20261012/current-prad.json`。汇总本次 7 cm 历史：向外肩部偏差约 -10～-14，首次回撤 -25、随后持瓶回撤 -23；这是已有观测差异，不能直接认定方向补偿值、舵机故障或已经标定的回读偏移。合并固件确认仅转发 P/T 字段，没有在执行器中改写 001 目标，因此不继续使用旧本地 PWM 固件插值算法解释实板。

复用已审查过的工程外单轴诊断，准备 `restore_backups/shoulder-response-review-20261012/shoulder_slow_probe.py`：默认只显示计划、不打开设备；当前新完整起点检查通过且另有单次授权时，仅允许一次 `#001P0760T1000!`，其余轴不发调整，夹爪保持 1700，1.2 秒后采集三组六轴。目的为核对较慢、独立的同一肩部目标响应，不继续回程、不松爪或自动重发。六项隔离模拟通过：正常采集、错误起点零运动、缺轴起点零运动、短写不重发、持续偏差只记采集而不标到位、默认不开设备，物理串口调用均 0，日志 `slow-probe-tests.json` / `.log`。首次测试夹具把实例计数误当类计数，修正夹具后重跑，原日志单独保留；真实诊断代码未因该夹具修正改变。

正式十文件摘要与 23 个已接受追踪文件均复核一致，诊断入口 SHA `9929e0f9c225da4a2d9fa372750dcd65da6462f1bf46a2dcf5904a6d818d2ee9`，串口空闲。用户对所说明的持瓶单轴路径及现场安全明确回复“确认”后，仅执行一次。实机目录 `debug_logs/manual-shoulder-slow-probe-20261012-185204/`。发送前完整状态 `[1500,737,2120,2164,1500,1700]`，唯一运动帧 `#001P0760T1000!`，完整写入 15 字节。随后三组原始六轴为 `[1500,737,2120,2163,1500,1700]`、`[1500,738,2120,2163,1500,1700]`、同第一组；001 原始回包分别 `#001P0737!`、`#001P0738!`、`#001P0737!`。审计累计 1 条运动、24 条 PRAD，无额外轴动作、回程、松爪、PDST 或重发。

机器 `ok=true` 表示已采集诊断，`arrival_confirmed=false`、`grasp_return_complete=false` 保留未到位、未完成抓回的事实。这一对照未靠 1 秒单轴时长消除反馈偏差，不能据此把软件改为更长 T、增加统一补偿、放宽门槛或假定目标 760 已实测达到。由于同一目标之前已发过且新对照没有独立的实物角度测量，也不能仅凭这次回读断言实际未动或特定控制故障。现场单轴动作观察已向用户询问，记录时尚未回复；不将上一段回程的“小幅回收”确认当作本次单轴观察。

本轮没有修改正式抓取源代码、点位、公共适配器、固件或原追踪。当前夹爪回读 1700，诊断结束并释放串口，单次授权已消耗，完整抓回仍未实现。原始证据保存 `restore_backups/shoulder-response-review-20261012/slow-probe-real-evidence.tar.gz`，操作范围记录已标记实际执行和授权结束。补充前本地文档备份 `restore-backups/shoulder-slow-real-docs-before-20261012-185646/`，板端同步前做对应增量备份。

### 第71节现场补充与回程次序候选

用户随后对本次 001 单轴动作明确回复“看见移动”，记录在该实机目录的 `operator-verification.json`：**实际移动已确认，目标位置尚未确认**。该回复没有单独回答本次之后是否仍夹住，保留这一区别；不把可见移动等同于已到 760，也不据原始 737/738 回包认定完全没动作。原机器摘要和反馈不改，不自动续行。

为避免继续盲试同一目标的 T 或放宽门槛，准备独立的回程次序候选 `restore_backups/shoulder-response-review-20261012/shoulder_first_return.py`，正式全流程暂不修改。新方案从新完整 `[1500,738,2120,2163,1500,1700]` 附近开始：仅 001→用户实测最近点的 800、1 秒；通过原严格六轴检查后，肩部保持 800，三段只发 002/003，依次到 `(2213,2253)`、`(2307,2327)`、`(2400,2400)`；最后按原各轴 T 规则 5 秒回检索夹紧 `[1500,2299,2450,910,1500,1700]`。夹爪保持 1700，不在中间反复重发肩部或夹爪。第一肩部步骤和三段肘腕步骤仍从新实测检查最大变化 120 PWM；固定轴、005、20 PWM 到位门槛、失败停止和只读确认都保留。

该方案改变肩、肘、腕的先后次序，瓶子可能先升高及回收，属于新的待现场核对路径；仅数值在既有点位范围内不能证明无碰撞，未将其写成实机修复。八项隔离审计模拟全部通过、物理串口调用 0：正常五段仅 13 个原协议单轴帧、错误夹爪起点零运动、肩部起点改变零运动、缺轴起点零运动、第四帧短写止住、肩部持续偏差只发第一帧、肘腕运动期间肩部被动超差阻止后续、默认不打开串口。成功夹具同时断言中间不发送 001，005 仅最后一帧保持 1700；日志 `shoulder-first-tests.json` / `.log`。保持正式源码和原追踪不变，真实试验必须重新确认瓶子仍夹稳、这条新路径和线缆无干涉、现场可急停；本节记录时新候选尚未运行真实运动。

### 第71节 19:38 实机补充：肩部先回候选仍未通过，停止后持续偏差

用户对上述具体新路径、瓶子仍夹稳及现场条件回复“确认”。执行前再次核对入口 SHA `fc04cbd0999e300c96929bf707c98503250f1891934a363f5f0cefc8a9e3a6b3` 和串口空闲，仅执行一次 `shoulder_first_return.py --execute`。实机目录 `debug_logs/shoulder-first-return-real-20261012-193809-822007/`。新完整起点 `[1500,738,2120,2163,1500,1700]`，仅发送一次 `#001P0800T1000!`，完整写入 15 字节；其余五轴没有运动指令。

原 1 秒阶段及 settle 后，首次六轴为 `[1500,773,2120,2163,1500,1700]`，001 误差 27；随后 3 秒只读确认得到 11 组新完整状态，001 为 774～776，最后 `[1500,776,2120,2164,1500,1700]`，仍超出原 20 PWM 门槛。立即停止，确认完成回程段数 0；三段肘腕回收和最终检索回程均未发送。实际运动 1 帧、PRAD 84 条，没有动作重发、续行、松爪、额外闭爪或 PDST。机器失败摘要原样保留，`audit-summary.json` 标记单次授权已执行结束。

停止后独占串口，底层仅允许精确六轴 PRAD；再采集 12 组新完整状态、72 条查询、0 运动，001 稳定在 776～777，002=2120、003=2162～2164、005=1700，记录 `post-stop-prad.json`。这是停止数分钟后的独立观测，不改写原 3 秒检查结果；持续 23～24 PWM 偏差也不支持仅延长等待即可到位。用户对“瓶子随臂移动、现在仍夹稳”回复“是”，独立存入 `operator-verification.json`：实物移动与持瓶已确认，800 的实际目标位置未确认。

本次证明肩部先到最近值、再收肘腕的候选同样未通过首段；没有将其替换进正式 `run_manual_distance_grasp.sh`。当前连续脚本可以完成已验证的变形、伸近及夹瓶，稳定完整抓回仍未实现。现有证据定位到肩部目标与原始 PRAD 的持续差异，尚不能区分实际位置偏差、反馈映射误差或负载下的偏差，不能据此判定舵机损坏、伪造偏移标定、放宽门槛或自动追加目标修正。下一步需要独立的肩部实际位置核对及与 PRAD 的对应证据，之后才能设计有依据的反馈处理或路线修改。原追踪、点位、限位、固件和正式抓取源码均未修改。

## 72. 2026-10-12 用户明确要求提高容错，独立手动抓取肩部调整为 35 PWM

用户在获知当前尚未完整抓回后明确要求“把容错提高，只要能到那个点就行”。该新要求授权软件容差修改，取代此前不放宽此门槛的要求，但不新增真实运动授权，也不授权改零点、点位或限位。本次仅对独立 `manual_distance_grasp.py` 的 001 肩部采用 ±35 PWM，覆盖近期实机持续 23～27 PWM 偏差；002/003 仍 ±20、005 仍 ±10，000/004 仍精确 1500。统一用于起点、阶段到位及 3 秒只读确认，原 120 PWM 实测单步检查、五秒阶段、逐轴 40 ms、必经最近点和倒序抓回不变。没有改成第 71 节失败的肩部先回路线，没有修改公共串口适配器、固件或已接受追踪。

公共驱动保留原 20 PWM 比较；独立入口仅在动作完整写出、存在完整且新鲜六轴快照、失败属于位置偏差时按本入口门槛重新核对。接受时 `STEP_RESULT.tolerance_acceptance` 保存原失败原因、实际偏差和各轴门槛，真实 PWM 不改写。计划和摘要的 `tolerance_pwm_by_axis` 为 `[0,35,20,20,0,10]`。缺轴、模拟冒充真实、过期反馈、短写或固定轴/夹爪偏差不因肩部容差而通过；超过 35 的肩部偏差仍最多只读确认 3 秒，需连续两次新六轴合格才继续，否则停止，不补发运动。容错提高仅改变允许的反馈误差，不证明实际位置等于目标，也不代表新标定或距离更准确。

在板端工程外 `restore_backups/manual-shoulder-tolerance-20261012/staging/` 验证 **47 项通过，0 failures、0 errors，物理串口调用 0**：32 项手动抓取、15 项串口回读。新增完整 7 cm 流程回归保留首次回撤的原始偏差 -23/-25/-27/±35，13 段、78 个原单轴帧完成且不重发；±36 持续偏差在首段回撤后停止。固定轴、002/003 和夹爪超差测试保持拒绝；只读确认、缺轴、短写、旧快照及原完整路线回归保留。为继续覆盖延迟确认，将旧等待测试的首偏差由 -25 改为 -40、后续合格值改为 -30/-29，未删除持续偏差保护。首轮 32 项通过；发现串口回读测试文件实际为 `test_serial_readback.py` 后，修正发现路径并断言两组测试均非空，完整 47 项通过，日志 `tests-complete.log` / `tests-complete-summary.json`。

修改前本地备份 `restore-backups/manual-shoulder-tolerance-before-20261012-201754/`；板端在正式部署前备份五个变更文件和部署摘要。仅逐文件部署源码、测试及三份说明，部署前后核对十文件摘要和 23 个追踪冻结文件。公开命令不变。本次未发送任何真实运动，也未从当前持瓶姿态自动续行；旧的独立审计入口因正式源码哈希变化会拒绝执行，需要重新审查范围才能使用。提高容错后的完整真实夹瓶抓回尚待现场验证。

## 73. 2026-10-13 增加当前姿态到检索开爪的前置过程

用户明确要求在原六步之前增加自动恢复检索的过程，无需先手动输入点位。仅在独立手动抓取 CLI 连接后、进入原 `run_cycle` 前调用 `restore_search`：先取得新完整六轴、检查非模拟和新鲜度及既有各轴范围；已满足检索开爪姿态 `[1500,2299,2450,910,1500,1112]` 时跳过前置运动，否则显示当前姿态和恢复目标。真实模式需要终端输入 `yes`，确认物体已取下或稳妥支撑、当前到检索及后续路径和线缆无干涉、手离开并可现场急停；其他输入或未提供确认回调均零运动停止。该确认在软件入口中执行，本次开发没有代替现场输入或运行实机。

确认之后重新读六轴，与刚确认的状态比较；显著改变、缺轴或过期反馈均在发送前停止。仅执行一次五秒检索目标，复用现有逐轴 40 ms、各轴短时 T 和整体五秒等待，开爪目标 1112。取得完整六轴并通过当前容差后，才进入原六步并再次检查新起点。恢复失败立即停止，不发最近变形、伸近、闭爪或重试。任意可读姿态不代表任意路径无碰撞，脚本没有凭 PWM 自动避障；未知物体持握也不能由 005 读数可靠识别，因此保留具体现场确认。原真实动作单次规则、失败保持、无 PDST、点位、限位及已接受追踪均保留。

前置过程用独立 `RESTORE_CHECK/START/RESULT/CONFIRMED/SKIPPED` 事件和 `preparation_steps_completed` / `preparation_skipped` 记录，不混入原抓取段数。预览与 `plan.json` 显示条件式前置五秒目标，不打开设备；`--check_arm` 仍纯只读、不询问距离或恢复确认。原严格 `run_cycle` 本身保留，已有单次诊断的起点假设不会被静默改成自动恢复。原六步、必经最近点和倒序抓回不变；原流程约 25 秒，需要恢复时额外五秒，仍没有总时限。

工程外 `restore_backups/manual-auto-search-20261013/staging/` 中 **55 项测试通过，0 failures、0 errors，物理串口调用 0**（40 项独立手动抓取、15 项串口回读）。覆盖上电直立、旧追踪、持瓶闭爪与 000/004 非 1500 起点的确认恢复及完整原路线；已在检索姿态不发送冗余运动、拒绝或缺少确认不松爪、恢复短写或到位失败不执行抓取、缺轴/过期/越界/模拟反馈阻止恢复、确认期间状态改变零运动、CLI 模拟记录前置完成，以及真实模式替身输入 `yes` 完成 72 帧、输入 `no` 零帧。真实模式替身不接触设备，不是实机验证。首轮 54 项通过，补充终端确认整入口用例后完整 55 项通过，日志 `tests-complete.log` / `tests-complete-summary.json`。

本地修改前备份 `restore-backups/manual-auto-search-before-20261013-201437/`；板端在逐文件部署前保存源码、测试、三份说明与部署摘要。部署前后核对十文件摘要和 23 个追踪冻结文件，不整体覆盖工程或配置。`指令合集.md` 第 10 节更新为“自动动作顺序”七项，旧历史中要求手动恢复的条目明确标为旧版本记录。启动命令仍为 `bash ~/rk3588_ai/scripts/run_manual_distance_grasp.sh --execute`。本次仅软件修复、隔离验证和部署，0 真实运动，新增恢复及提高容差后的完整实机抓取抓回仍未验证。

## 74. 2026-10-13 加快三段变形，保留抓取与回撤速度

用户要求加快机械臂变形。独立手动入口新增默认 `TRANSFORM_DURATION_MS=3000` 和 `--transform_ms 3000/5000`：仅前置检索恢复、必经最近变形、最终检索夹紧回程由原五秒缩短为三秒；原目标、路径、六轴单帧顺序、40 ms 间隔、各轴小变化短时 T、20/35/10 PWM 容差及失败停止不变。伸近和分段回撤仍按原五秒总预算分段，闭爪仍五秒，没有通过缩短等待跳过回读。现场恢复提示、预览和计划显示实际选择的变形时间，摘要 `transform_duration_ms` 保存该值。参数为 5000 时恢复原五秒变形速度，普通启动命令不变。

非零距离的计划运动时间约由 25 秒缩短为 21 秒；前置恢复需要时额外三秒，另加逐轴间隔、settle 与回读时间，实际速度和总耗时未实机测量。更短时长会改变关节运动的相对时序及带物回程速度，模拟不能证明碰撞路径或负载动作安全。新的真实启动仍需现场确认整段路径及线缆，恢复需要时终端 `yes` 确认保留。本次没有真实运动，不复用此前单次授权，没有改固件、点位、限位或原视觉追踪。

在工程外 `restore_backups/manual-transform-speed-20261013/staging/` **57 项测试通过，0 failures、0 errors，物理串口调用 0**（42 项独立手动抓取、15 项串口回读）。新增速度对照覆盖 0/5.25/10.5 cm，断言新旧计划的每个目标完全相同、仅最近变形和最终检索时间改变，前置恢复分别等待 3000/5000；CLI 旧速度回归验证恢复、最近变形和最终回程都为 5000。原完整流程、终端确认、缺轴、短写、超差、旧反馈和到位等待测试保留。日志 `tests.log` / `tests-summary.json`，没有运行真实运动验证。

本地备份 `restore-backups/manual-transform-speed-before-20261013-203508/`；板端部署前另备份五个变更文件及部署摘要，逐文件部署后复核十文件摘要与 23 个追踪冻结文件。`指令合集.md` 第 10 节和手工距离说明更新三段变形时间与旧速度选项，历史五秒记录保留为当时事实。当前更快的完整实机抓取及抓回仍待验证。

## 75. 2026-10-13 将原径向距离流程扩展为底座方向可选的扇形候选

用户要求每条方向线复用原直线抓取范围，000 可在 800～2400 转动。本次仅在独立手动入口增加 `--base_pwm`，严格验证为 800～2400 的整数，默认 1500 保留原正前方计划、点位、阶段时间和动作段数。距离仍为所选方向最近点前方 0～10.5 cm，不是距基座的半径，也没有建立 PWM→角度标定。000 范围为用户本轮指定的功能范围，未宣称已实机标定；其余五轴点位及限位、原配置表和视觉追踪不变。每条方向线的 001～005 序列与原直线计划完全相同，000 在径向流程中固定为所选值。

底座转向安排在折叠检索姿态：前置恢复到标准检索 1500 后，新增 `BASE_TURN_OPEN` 分步只发 000；随后变到该方向最近点，再执行原接近、闭爪和倒序退回最近点。最终先在该方向折叠成检索夹紧姿态，再用 `BASE_RECENTER_CLOSED` 分步只发 000 回 1500，末态仍 `[1500,2299,2450,910,1500,1700]`。不在伸出姿态扫描其他方向，也不自动反复抓取。转向步最多规划 100 PWM、至少 600 ms，基于当前完整 PRAD 的原 120 PWM 实测单步门槛保留，每步完整读六轴并核对未发指令的其他轴，失败停止、不自动续行。

`Step.command_axes` 标记新增底座阶段仅 `(0,)`，其余原步骤仍六轴；源码没有改公共串口驱动。000 在非 1500 目标处采用公共驱动原 20 PWM 到位容差，标准起点与最终 1500 保留精确值；004 仍精确 1500，001 的 35、002/003 的 20 和夹爪 10 均保留。000 的超过 20 偏差不会加入 001～003 的延迟确认而被忽略。计划及摘要记录 `base_pwm`，预览记录 `sector_cartesian_calibration_confirmed=false`，实际回读保留；距离表仍是原 1500 方向的近远点，不覆盖为多方向标定。

工程外 `restore_backups/manual-fan-grasp-20261013/staging/` **63 项隔离测试通过，0 failures、0 errors，物理串口调用 0**（48 项独立手动抓取、15 项串口回读）。新计划对照覆盖方向 800/1200/1500/1900/2400 与距离 0/5.25/10.5，断言原五轴路线及时长一致、必经对应最近点、转向仅在折叠姿态且仅命令 000、末态持瓶回中；单帧替身完整运行两端和中央方向的近中远距离。方向越界、小数和非数字零设备拒绝；转向首步 21 PWM 超差或短写只发一帧后停止，没有最近变形；非中心 000 20/21 边界与中心/004 精确检查、CLI 预览及模拟记录均通过。原默认路线的 57 项回归保留，日志 `tests.log` / `tests-summary.json`。

本地修改前备份 `restore-backups/manual-fan-grasp-before-20261013-205759/`，板端部署前再备份五个变更文件及摘要，逐文件部署并核对十文件摘要和 23 个追踪冻结文件。`指令合集.md` 第 10 节增加方向参数、预览/模拟/真实命令及九步流程；原基础抓取命令不变。全区域实际几何、碰撞路径和端点持瓶抓回未实机验证，不能把相同关节序列与 mock 当作完整扇形工作空间的物理证明。本次未发送真实运动，新的扇形实机试验仍需具体方向、当前姿态与现场路径确认。

## 76. 2026-10-13 扇形实机通过转向与变形，第一段伸近停在 002 持续偏差

用户告知刚运行的脚本卡在一半。最新真实目录 `debug_logs/manual-distance-20261013-211245/`，距离 5.25 cm、000=1200、变形 3000 ms，前置恢复确认一段；三段只转 000 和最近变形通过，抓取计划确认 4 段。第一段伸近目标 `[1200,788,2312,2331,1500,1112]`，发送前实际 `[1200,791,2400,2383,1500,1112]`。六个单轴帧全部写出，001 T0040、002 T1160、003 T0680，其余 T1250。首次完整状态 `[1200,784,2337,2331,1500,1112]`，002 误差 25；3 秒确认的 11 组六轴中 002 持续 2336～2339，最后 2337，仍超原 20 PWM。立即停止，尚未闭爪、径向抓回、最后折叠或回中。不是 000 扇形转向失败、缺轴或总流程时间上限；不能将紧邻的 `manual-distance-20261013-211204/` 模拟成功当作此次实机成功。

先核对正式十文件摘要与 23 个追踪冻结文件均一致，独占串口底层只放行精确 PRAD，再取得三组新完整 `[1200,784,2337,2331,1500,1112]`、相同第二组、第三组 002=2338，18 查询、0 运动。记录 `restore_backups/manual-fan-elbow-review-20261013/current-prad.json`，真实失败日志原样归档 `original-trial-evidence.tar.gz`。后续数分钟仍偏差，不能靠延长等待或选一次临界值改写原失败；没有根据回读断言舵机硬件损坏。

沿用用户此前“把容错提高”的持续授权，依据新证明的肘部偏差，仅将独立入口 002 同样设为 ±35；001 保持 35、003 保持 20、005 保持 10、000 非中心 20/中心精确、004 精确值不变。原目标与标定不改、实际值不伪造，`tolerance_acceptance` 仍保留原 20 门槛的失败原因和实际偏差。扩大 002 门槛后，原规划 100 加 35 可能超过原 120 实测单步上限，因此同步把径向规划最大步幅缩为 85；底座独立 `BASE_SEGMENT_PWM=100` 保留其 20 余量。实际 120 门槛没有放宽，方向及目标距离的端点相同，径向段数可能增加。伸近/回撤仍约五秒预算、每段最低 600，三段变形仍 3000，闭爪仍 5000。

工程外 staging **66 项隔离测试通过，0 failures、0 errors，物理串口调用 0**（51 项独立手动抓取、15 项串口回读）。新增直接重放原失败目标和发送前状态，保留 2337/2339 原始反馈且 25/27 偏差按新门槛确认，仍仅原六帧、无重发；5.25/10.5 cm 完整扇形替身在肘部持续 35 偏差下完成，每个实际有界步骤不超过 120；36 偏差在首段伸近后停止、不闭爪。旧 7 cm 延迟回程夹具随分段增多从 13 段改为 15 段、对应首次回撤帧索引更新，持续肩部偏差、缺轴、旧快照和孤立合格读取的拒绝语义保留，不删除故障用例。日志 `tests.log` / `tests-summary.json`。

本地备份 `restore-backups/manual-fan-elbow-before-20261013-211710/`，板端部署前另备份五个变更文件和摘要，逐文件部署后再次核对十文件与 23 个追踪文件。第 10 节和手工距离说明更新当前肘部容差及 85 步幅，历史失败摘要不改。本次修复仅日志核对、只读查询、软件和隔离验证，0 新真实运动，未自动续行或复测；修改后的完整实机扇形夹瓶抓回仍待现场验证。

## 77. 2026-10-13 首次完整扇形方向夹取、抓回及回中成功，用户现场确认

用户随后明确回复“成功了”。重新核对最新真实日志 `debug_logs/manual-distance-20261013-212939/`：5.25 cm、000=1200、变形 3000 ms、非模拟，19 个计划阶段全部 `STEP_CONFIRMED`，所有运动 `command_written=true`，事件共记录 84 个完整发送帧。顺序为三段底座转向、最近变形、五段伸近、1700 闭爪、五段倒序回收、所选方向折叠检索、三段持瓶回中。前置恢复被跳过，起点已满足标准检索开爪状态，因此本次没有证明任意姿态的自动恢复已可靠完成。

末态计划 `[1500,2299,2450,910,1500,1700]`，真实六轴 `[1500,2295,2450,927,1500,1700]`，满足当前原门槛，不用计划值替代实测。事件起止约 36.367 秒，包含阶段等待、串口回读和逐轴间隔，不是纯电机插值时间。第 6 阶段 002 目标 2260、实际 2286，26 PWM 按新 35 容差接受；第 11 阶段 001 目标 760、实际 735，25 PWM 按既有 35 接受，两次原始偏差和接受依据在 `tolerance_acceptance` 中保留。其他段确认通过，没有失败后的自动重发、PDST、额外松爪或代理新运动。

用户现场“成功了”与完整非模拟执行共同作为**本次参数实际抓取并抓回成功**的记录；独立保存 `operator-verification.json` 与 `verification-evidence.json`，不改机器原 `summary.json` 的 `grasp_success_confirmed=false` 或 `cycle_command_confirmed_grasp_unverified`。前者仍是本入口无法自行判定瓶子夹持的机器状态，后者由独立现场证据补充。没有因此修改标定、配置、容差或控制源码，也没有声称 800/2400 两端、其他距离、长时间持瓶或重复稳定性已验证。

前一轮 `manual-distance-20261013-212914/` 是不同的真实恢复失败：003 目标 910、初始 938，三秒后 936，超出 20，停止于前置恢复、抓取阶段 0。该失败与后续完整成功分别保留，不抹去、也不把后续检索起点当成此前失败时的合格读数。当前三秒恢复的所有起点可靠性仍有这个限制；本次没有自动重发或擅自调整 003 门槛。成功流程由用户运行，代理本轮仅只读日志、保存现场回复和更新说明，0 新运动。

最新资料工程外归档 `restore_backups/manual-fan-success-20261013/real-success-evidence.tar.gz`，源码和部署十文件、23 个追踪冻结文件均核对一致。修改前本地三份说明备份 `restore-backups/manual-fan-success-docs-before-20261013-213201/`，板端同步前另做文档与摘要增量备份。第 10 节及手工距离说明将此具体实机成功置顶，历史失败和未验证范围保留。下一轮须先取下或稳妥支撑所夹物体，再确认新路径，不能因这次成功自动重复或松爪。

## 78. 2026-10-13 增加方向与距离交互输入，复用实机成功流程

用户要求能自行输入方向和距离。只修改独立入口的参数收集：不提供两项数值时，先询问 000 方向 PWM（800～2400，回车为 1500），再询问所选方向最近点前方距离 cm（0～10.5）。方向整数及距离有限范围由原验证器检查，错误输入提示重输，全部合法后才加载计划及连接设备。输入阶段 EOF/Ctrl+C 取消，尚不构造适配器或发送动作。真实阶段中的原停止处理、恢复现场 `yes`、物体支撑条件和完整回读保留。

继续使用 `bash ~/rk3588_ai/scripts/run_manual_distance_grasp.sh --execute`，无需把数值写在命令中。裸命令交互预览，`--dry_run` 交互模拟；只提供 `--base_pwm 1200` 时仅问距离，只提供距离数字时保持原默认方向 1500，两项均提供时不问数字。`--check_arm` 不询问数值、仍纯只读。没有增加新控制脚本副本、框架或依赖；已验证的 `build_plan`、动作执行、路径、点位、变形速度、容差与限位均未修改，前置恢复和夹紧回程保持原实现。

工程外 `restore_backups/manual-interactive-20261013/staging/` **72 项隔离测试通过，0 failures、0 errors，物理串口调用 0**（57 项独立手动抓取、15 项串口回读）。新增六类验证：交互输入 1200/5.25 与明确参数的实机成功计划全部点位一致、19 阶段模拟完成；空方向默认 1500、仅预览不构造适配器；非法方向/距离/nan 在输入阶段重试、零设备；明确方向只问距离和明确距离默认方向兼容；方向或距离输入 EOF/Ctrl+C 不构造设备；真实模式隔离替身按输入执行完整 84 帧并回到检索夹紧末态。真实替身仍不接触物理串口，不将此次输入测试写成新实机抓取。

本地修改前备份 `restore-backups/manual-interactive-before-20261013-213920/`，板端部署前备份源码、测试、三份说明和摘要；逐文件同步并核对十文件摘要及 23 个追踪冻结文件。第 10 节改为“启动后输入方向和距离”，提供实际提示示例及交互预览/模拟入口。本轮 0 真实运动，没有自行打开仍保持 1700 的夹爪或再次运行成功流程，现有实机成功记录不改。

## 79. 2026-10-14 独立视觉朝向与原手工点位抓取入口

用户要求沿用 YOLO 抓瓶子，以最近变形姿态观察，只调 000 朝向；物体进入最近点前方 0～10.5 cm 且静止后复用原手工自动抓取，太远或不在可抓位置只朝向，并明确不能影响已经做好的手动输入脚本。用户本轮随后选择“暂时不能摆放三个已知距离，先完成脚本与模拟验证”。本轮没有新增现场运动授权，也没有发送真实运动。

新增五个独立文件：`arm_grasp_pipeline/visual_manual_grasp.py`、`tools/visual_manual_grasp.py`、`tests/test_visual_manual_grasp.py`、`docs/VISUAL_MANUAL_GRASP.md`（后三者均相对 arm_grasp_pipeline），以及 `scripts/run_visual_manual_grasp.sh`。只在指令合集末尾新增第 11 节，不修改第 10 节内容。原手工入口、源码、点位表、测试、通用串口、既有追踪文件均不改。

新入口默认真实相机/YOLO/PRAD **只读**，Serial.write 底层仅放行精确 `#00[0-5]PRAD!`，不发初始化。`--execute` 必须终端确认完整路径后，必要时用 3 秒到 `[当前方向,800,2400,2400,1500,1112]` 观察并开爪；已在最近姿态则跳过。跟随只发 000，范围 800～2400、每步最多 20 PWM/100 ms，其他轴不发调整，但每步完整查询六轴并核对未调整的轴。没有总流程时限。相机/YOLO/UI 主线程与单一串口工作线程分开，等待到位时继续显示和更新身份；不逐帧存图或打印距离。

距离判定不能直接使用相机原始深度。只读离线核对原模型：最近点闭爪 TCP 约 `(0.2758,0,0.0802) m`，最远约 `(0.3523,0,0.0211) m`，水平差约 76.5 mm、高度差约 59.1 mm，与人工端点水平 105 mm、近点仅高 10～20 mm 不符。此模型输出不是新实测，也没有据此调整标定、零点、TCP、硬限位或永久高度补偿。

因此新入口使用独立、实测的最近姿态相机距离表：同一瓶子、同一支撑面、相机/腕部固定，在 0/5.25/10.5 cm 三个已知位置分别只读采样，至少 15 帧/1.5 秒稳定，记录相机三维点、完整实际 PRAD、相机序列号/内参/分辨率/安装标识及原脚本、点位表、运行配置哈希。校验实际尺度与中点直线一致性，禁止外推成可抓距离。运行时离采样路径的横向/高度偏差超过 8 mm，或相机相关轴回读较采样参考偏差超过 5 PWM，不触发抓取。保留原至少 170 mm 的可信深度下限；不能看到完整瓶身、深度无效或安装改变时必须改善成像并重采样。**未提供任何虚构距离表；当前抓取未启用。** 此表是同瓶条件下的相机局部映射，不宣称任意瓶形、所有方向或手工 PWM 插值已成为准确笛卡尔标定。

触发要求同瓶、完整框、最新对齐深度、在有效范围、至少 15 个新帧且持续 1.5 秒静止，底座修正/换身份/丢失/重复帧/间断均重新计时。检测沿用原运行配置阈值（当前 0.25）；采样及自动抓取至少 0.45。运动前再次读取完整 PRAD、核对相机参考及瓶子未离开静止锁位置，避免串口等待后直接使用过期触发。

抓取计划直接取原 `build_plan` 中 `NEAR_OPEN` 后的完整后缀：当前已到最近姿态，不先回检索重复变形；之后原分段接近、1700 闭爪、倒序退最近、折回检索夹紧、折叠时 000 居中，全程原点位和速度、120 PWM 单步门槛、各轴原容差及三秒只读到位确认保持不变。接近/闭爪前核对最新 RGB 同瓶身份；相机运动后不再把画面套进原最近距离表。失锁或新帧不及时则停止，完成一轮后夹紧保持并退出，不自动松爪、重复、恢复或 PDST；实际夹住仍需现场确认。Q/Esc/Ctrl+C 只阻止后续指令，已发送一步可能继续。

最终候选在工程外 `~/restore_backups/visual-manual-20261014/staging/rk3588_ai/` **113 项隔离测试通过：41 项新入口、57 项原手工、15 项串口回读，0 failures/0 errors，物理串口调用 0**。真实主循环的隔离替身覆盖静止范围内完整抓回、范围外不闭爪、缺表仅 000、无深度仅 000、低置信度仅朝向、默认只读零运动；另验证测距尺度、横向/高度排除、相机/原文件变化拒绝、慢移动不被滑动窗口接受、失锁/歧义/旧帧、触发后姿态变化、发送前新图复查、实际单步上限与失败不重发。NoMachine 的 GTK `VISIBLE=-1` 兼容处理沿用原追踪的 AUTOSIZE 后备，包含有效窗口及关闭分支测试。

实际只读核对：19:50 六轴约 `[1500,789,2400,2381,1500,1112]`，符合最近姿态原容差；不能视为精确到目标或新几何标定。D435 `8086:0b07` 在 USB3，CH340 `1a86:7523` 在 `/dev/ttyUSB0`，启动前串口无占用。D435 序列号 `939622074520`，实际 RGB 640×480。20:11 最终候选以 NoMachine OpenCV 完成 **180 帧 / 16.499 秒（含启动）、平均推理 34.570 ms、192 条只读 PRAD、0 条运动**。本次 `bottle_frames=0`、有效瓶子深度 0；此前一次 120 帧仅出现瞬时检测，未形成稳定锁。用户表示已将瓶子放入画面，但当前程序所读 D435 未验证出稳定瓶子，不能据用户回复冒称识别或测距已成功。首次画面与运行摘要、终端日志保留在工程外，未自动运动寻找瓶子。

本地资料 `D:\Agent\restore-backups\visual-manual-20261014\`；板端资料 `~/restore_backups/visual-manual-20261014/`。修改前本地备份两份说明；板端逐文件部署前备份修改文件与旧摘要，并复核原十文件摘要和 23 个追踪冻结文件。新入口另建部署摘要，原十文件摘要仅更新本次两份说明的哈希，手工控制及追踪源文件保持原字节。软件和模拟完成；现场三点采样、稳定瓶子视野及一次新入口真实夹持/抓回仍待验证，不复用历史单次授权。

补记此前独立手工运行的已保留失败：`debug_logs/manual-distance-20261013-215445/` 的 2200/10.5 cm 第二段接近 002 目标 2244、首次回读 2313，三秒确认仍为 2319，持续超出 35 PWM，未闭爪或抓回。与 1200/5.25 cm 已成功的一次区分；本次不通过抹掉该失败、放宽原容差或修改手工源码来实现视觉入口。

## 80. 2026-10-14 核对 NO BOTTLE：实际识别通过，分开检测与追踪提示

用户反馈瓶子放在眼前仍显示 `NO BOTTLE`。本轮先核对进程与占用，未发现运行中的相机/机械臂程序或串口占用，随后仅采相机，不发真实运动。20:20 的 D435 画面主要是人员、椅子与桌面；用户随后明确当时“没有瓶子”。低阈值诊断中的背景 `bottle≈0.06` / `cup≈0.20` 不是已确认的待抓物，不能用该物的局部放大结果说明用户瓶子识别已修复，也没有将实验裁图策略或低阈值部署到正式入口。

用户回复“已经摆好了”后，20:24 同一 D435、同一原 YOLO11 RKNN 模型采集 90 帧：**90/90 帧有达到原 0.25 阈值的 bottle，最高 0.9093，86 帧通过稳定追踪**。20:25 再运行未修改的正式 `run_visual_manual_grasp.sh --max_frames 180`：**180/180 帧检测到瓶子，首帧分数 0.7493，平均推理 31.199 ms，174 条只读 PRAD、0 条运动**。真实样张是透明百事瓶，顶部贴画面上沿，框约 `[453,1,572,355]`；所以完整框门槛阻止测距，有效三维深度帧为 0。这是“已识别，但瓶身出画”的条件，不是模型加载或类别映射失效。

上述正式日志还证明一处提示缺陷：所有帧都有 bottle 检测，但追踪偶发拒绝当前帧时，原界面仅检查 `tracked.bbox`，仍会显示 `NO BOTTLE`。本次仅修改新视觉入口的显示：无检测、已检测未锁定、稳定身份等待、新图过期、瓶身截断分别提示；每个瓶子框显示 `bottle 0.xx`，底部显示实际 D435 序列号和本帧瓶子数。保留原检测阈值 0.25、采样/抓取至少 0.45、目标身份及完整框、深度、静止和运动检查，不将 cup 当作瓶子，不改原手动入口或原追踪。

新增五项提示回归覆盖无检测、存在检测但失锁/歧义/旧帧、稳定身份等待、贴边截断、旧图与缺映射区分；与原视觉流程、手工流程及串口测试合计 **118 项隔离测试，0 failures/0 errors，物理串口调用 0**。本轮没有真实追踪转向、初始化、闭爪或抓回，不把成功检测写成实际抓取。距离表仍未进行现场三点采样，自动抓取仍禁用。

资料和修改前备份位于本地 `restore-backups/visual-bottle-detection-20261014/`、板端 `~/restore_backups/visual-bottle-detection-20261014/`；包括无瓶和有瓶原图/检测记录、正式入口日志/摘要和新测试日志。逐文件部署前备份新增入口及测试、三份说明和原部署摘要；更新新入口自己的摘要、原十文件摘要的两份说明哈希，复核 8 个原功能文件和 23 个冻结追踪文件保持原字节。测试与现场识别验证相互区分；当前是否摆瓶、是否完整入画仍以新实时窗口为准。

## 81. 2026-10-14 抓取中允许同瓶残缺及近场类别衔接

用户说明接近抓取时瓶盖或瓶身必然可能出画、遮挡，要求大概像瓶子即可视作瓶子。本次调整独立新入口的抓取身份连续性；原手工距离抓取入口与原持续追踪不变，也不修改原点位、运动容差、硬限位或标定。识别与朝向原本就允许贴边瓶子；界面改为 `PARTIAL BOTTLE / recognized`，明确残缺也已识别，不再用“必须显示完整瓶盖”的措辞描述识别。

新增 `GraspBottleContinuation`，复用旧 `bottle_demo.RGBIdentityGuard` 及其位置/尺寸关联辅助函数，旧文件本身不改。只有已通过有效距离、完整参考、静止和置信度检查的瓶子才能建立本次抓取身份；开始接近后，以相邻新图的空间重叠、中心和宽度连续性关联，容纳贴边或内部遮挡造成的瓶身子框。原一般两倍面积变化门槛仍用于普通框，同瓶残片允许较大的有约束缩小；不是简单把所有框都放宽。近场相同位置的 `cup` 可作为旧 bottle 的别名，cup 至少 0.45，bottle 沿用原 0.25；保留原始类别，界面标注 `same bottle (cup)`，无已确认瓶子身份时不能从 cup 新选目标。

原模型有时会对同一位置同时输出 bottle/cup，跨类别且高度重合的重复框合并；空间不同的多个兼容候选仍判歧义。目标完全消失、位置明显跳变、旧图/重复图、观测中断后不能把缓存框当成新目标，也不在过期身份上自动恢复。接近前仍用最后的新完整 PRAD 和有效相机参考、最新目标位置做最后核对。第一段接近开始后，明确禁止再将移动腕部图像代入旧最近姿态距离表，深度不再刷新；后续接近/闭爪只用已锁定抓取点及新 RGB 同瓶身份，避免残缺框中心变化造成高度漂移。回撤保持原流程。

新身份关联在串口等待第一段运动之前也持续更新，避免新图一直到达但触发时的身份时间戳人为过期。串口工作线程仅通知首段接近开始，图像与关联仍在主线程，没有增加推理次数、逐帧存图或新的工作线程。摘要记录同瓶/残片/cup 别名帧数，首次残片和别名事件记录原始类别与 `depth_refreshed=false`。

新增 13 项相关回归：无瓶盖贴边、画面内遮挡子框、同瓶 cup 衔接、禁止 cup 初始建锁、禁止残缺/低分框建立新距离、附近无关 cup、类别/分数不符、双目标歧义、跨类重复框、完全丢失不冒充当前框、旧图/重复图/中断、较低分 bottle 延续已确认身份，以及**初始有效锁后全程仅有残缺 cup、无新深度，仍完成原接近/闭爪/倒序回撤/折回检索**的隔离流程。

新只读预览又发现观察阶段的失锁恢复问题：旧通用 tracker 过期后，返回的瓶子被持续拒绝为 `new detection would switch expired track; reset is required`。本入口现在仅在尚未触发抓取、没有运动在途的观察/只读查询期间，允许重建过期身份，清除原静止锁并重新测距、等待新稳定窗口；进行抓取时不允许换锁。另加 5 项回归，覆盖新的身份与静止计时、抓取中禁止重建、旧图/歧义不触发换锁，以及真实主循环替身经历瓶子消失再返回后重新静止才完成一次流程。最终合计 **136 项，0 failures/0 errors，物理串口调用 0**（64 项新视觉入口、57 项原手工、15 项串口回读）。真实完整抓取尚未进行，距离表仍未现场采样，不把模拟身份衔接写成实机成功。

本地与板端资料分别在 `restore-backups/visual-partial-bottle-20261014/`、`~/restore_backups/visual-partial-bottle-20261014/`。部署前增量备份三份新入口源码/测试、三份说明及摘要；逐文件核对测试候选字节，更新新入口摘要及原十文件的两份说明哈希，复核原 8 个功能文件和 23 个追踪冻结文件。只停止经 `/proc/<pid>/cmdline` 确认的旧只读预览以加载新代码，替换后仅开启新只读窗口，不发送真实初始化、朝向或抓取运动。

## 82. 2026-10-15 重启后重新核对中间观察姿态与瓶子，待已知距离采样

用户报告重启后已回中间变形姿态、瓶子重新入画，要求继续；本轮不将昨天的姿态、位置或单次动作授权用于今天。重新连接 `10.78.139.224`，18:09 板端启动约 20 分钟，D435 `8086:0b07` 在 USB3、CH340 `1a86:7523` 在 `/dev/ttyUSB0`，启动前无已知相机/机械臂程序及串口占用。原十文件摘要、23 个追踪冻结文件和七个新入口文件摘要均匹配，没有因重启修改源码、点位表、标定或限位。

18:10 的底层 PRAD 白名单只读核对，三组完整实际六轴分别为 `[1500,791,2400,2382,1500,1112]`、`[1500,789,2400,2381,1500,1112]`、`[1500,789,2400,2381,1500,1112]`，均符合原最近开爪姿态容差。未用目标值替代反馈，未自动恢复、初始化或转动关节。

正式新入口只读预览 `debug_logs/visual-manual-20261015-181027/`：**120/120 帧检测到瓶子，首帧分数约 0.5698，平均推理 34.504 ms，132 条 PRAD、0 条运动**。瓶子顶部仍触及图像上沿；残缺瓶身已识别，界面为 `PARTIAL BOTTLE / recognized`，并非模型失效。底层观察程序没有取得新的完整抓取坐标，`valid_depth_frames=0`，没有假报实际抓取。

随后仅对残缺框的可见瓶身做**诊断测距**：60/60 帧检测及深度质量检查通过，瓶身表面光轴深度为 **0.229～0.231 m**，末帧 MAD 约 2 mm、IQR 约 3 mm。该结果只是相机到可见表面的深度，不是“最近抓取点前方距离”，不能直接与手工范围 0～10.5 cm 比较；残缺框中心也未被用于新抓取位置。诊断记录标记 `diagnostic_only=true`、`grasp_coordinates_created=false`、`motion_commands=0`。

板端 `arm_grasp_pipeline/config/visual_manual_reach.json` 当前仍不存在；不能声称昨天已经完成视觉距离采样。本轮已询问是否可以在保持机械臂不动时，将同一瓶子依次放在最近抓取点、前方 5.25 cm、前方 10.5 cm 进行只读采样。用户当前瓶子的位置没有已知距离标签，不据此生成虚构距离表。现阶段已验证重启后六轴、识别和诊断深度可用；完整自动抓取仍需可靠距离对应关系与本轮现场动作确认。

本轮没有控制源码变更，因此保留上一轮 136 项隔离测试结果，未无意义重复测试。新资料在本地 `restore-backups/visual-resume-20261015/`、板端 `~/restore_backups/visual-resume-20261015/`，包括 PRAD 原始快照、当天真实样张、正式入口摘要和诊断深度记录。本次仅追加本节工作记录，部署前备份报告及两个部署摘要，更新报告哈希后再次核对原功能文件与追踪冻结摘要。

## 83. 2026-10-15 三个已知距离实际采样均未通过，保持 D435 安装与中间观察姿态

用户分别明确确认瓶子已摆在最近点 0 cm、前方 5.25 cm、前方 10.5 cm，机械臂和 D435 不动、手已移开。本轮只读检查，不沿用旧距离，也没有发送初始化、转向、伸近、闭爪或抓回指令。

| 已知物理位置 | 实际采集结果 | 距离表结果 |
| --- | --- | --- |
| 0 cm | 正式采样窗口 1899 帧、bottle 0 帧、PRAD 1644 条；另一次独立 RGB-D 诊断 60 帧仍为 bottle 0 帧 | 没有保存有效点 |
| 5.25 cm | 180 帧、bottle 0 帧、PRAD 180 条 | 没有保存有效点 |
| 10.5 cm | 180 帧、bottle 6 帧，最高约 0.2888；cup 172 帧，wine glass 85 帧，类别可同帧并存；PRAD 180 条 | 六次 bottle 深度均未通过质量检查，没有保存有效点 |

三处真实图像均显示瓶身很近、轮廓大幅出画。0 cm 诊断中，可见瓶身中央固定区域的非零深度比例为 0～1.39%，下方区域为 0～3.93%，并非可靠目标深度；10.5 cm 的 bottle ROI 失败分别为有效数量不足或有效比例仅 0.1%～0.3%。不能把零深度、零散像素或 cup 类别直接转成可靠瓶身坐标。没有以放宽深度范围、提高容差或旧 FK 伪造采样，`visual_manual_reach.json` 仍不存在。

5.25/10.5 cm 使用工程外的只读采样包装，复用正式入口，模拟窗口 S 键；只有原完整参考、置信度、深度质量、静止和完整 PRAD 检查通过后才可能保存。包装还有一层精确 PRAD 白名单，两个距离均无有效保存。摘要 `ok=true` 表示限定帧数采集正常完成，不表示标定成功。相机诊断中的固定 ROI 和残缺框深度均标记为诊断用途，没有生成抓取坐标。

用户随后明确要求 **D435 安装位置必须不变，且必须保持中间姿态观察**，因此不移动 D435、不改为其他关节观察姿态。新方向改为接入独立外置 USB 相机，从外部观察工作平面；需要新的平面位置标定，不复用本轮失败的三点或旧手眼。此前 Windows 与板端均未检测到外置相机，用户随后将其接到香橙派并确认固定。

资料：本地 `restore-backups/visual-resume-20261015/three-point-readonly-evidence.tar.gz`、板端同目录同名归档。包含三个位置的真实图像、对齐深度、诊断记录、正式摘要及工程外采样包装。本轮 2004 条采样 PRAD 均为查询，运动为 0；独立 0 cm 深度诊断未打开串口。旧只读窗口均先核对 `/proc/<pid>/cmdline` 后正常中断，设备释放后才开启下一程序。

## 84. 2026-10-15 外置 USB 相机接入香橙派并完成真实 YOLO 连续验证

用户同意接入独立相机，以保留 D435 安装和中间观察姿态。实测 `lsusb` 新增 **1908:2310 USB2.0 PC CAMERA**；V4L2 当前图像节点为 `/dev/video6`，`/dev/video7` 仅为元数据。设备 `uvcvideo`，支持 YUYV，640×480/352×288/320×240/176×144/160×120 各有 30、15 FPS 选项；没有假定 1080p、MJPEG 或深度。首次真实采集为 640×480、YUYV，样张已查看。

增加独立 `usb_camera_source.py`、`tools/external_bottle_preview.py` 和 `scripts/run_external_bottle_preview.sh`，复用原 `RknnYolo11Detector` 和原 YOLO11 RKNN。按 sysfs VID/PID 和只读 V4L2 QUERYCAP 选择目标图像节点，排除 D435/元数据节点；多台同型号须指定路径，明确路径仍校验 VID/PID。打开前后核对身份，空帧、断线、占用或权限失败直接报错，不退回索引 0、其他相机或旧图。采集使用设备默认参数，不增加框架、依赖或工作线程。

NoMachine OpenCV 960×520 实际验证 **30.006 秒、433 有效帧、640×480、实测处理约 14.397 FPS、平均推理 41.128 ms，356 帧检测到 bottle**。设备报告的 30 FPS 与实际处理帧率分开记录。采集帧实际进入原模型处理，保存首帧、首次瓶子帧及末帧，不逐帧存图；入口没有机械臂串口路径，`serial_opened=false`、`motion_commands=0`、`automatic_grasp_enabled=false`。

新增 10 项隔离测试，覆盖正确 USB 图像节点、排除 D435 与元数据、错误显式路径、同型号多设备歧义、权限失败、占用、热插拔身份变化、断线和空帧不能返回缓存图，以及读取返回时间不得冒充传感器采集时间。全部通过，物理串口调用 0。新图像输入尚未接入运动触发，普通 USB 图像没有深度，主机读取时间也尚未证明是传感器采集时间。

第一次外置样张视角朝上，调整后 30 秒末帧仍有瓶身截断、桌面不完整，因此没有谎报工作区标定完成。用户已再次调整外置相机，后续以新真实图像继续核对。整个扇形的平面位置映射还需分布在平面四角的已知点、独立检查点及基座/最近半径关系；同一直线三点不足以确定二维扇形，不能只因已经识别到瓶子就开始自动抓取。

本地与板端新增资料目录为 `restore-backups/external-usb-20261015/`、`~/restore_backups/external-usb-20261015/`。逐文件部署前备份摘要，新增入口另建部署清单；10 项测试日志、实际 30 秒日志/样张/摘要均已归档。原手动入口、点位表和原持续追踪保持原字节；旧 136 项流程测试保留，未因新增只读相机入口无意义重复。说明补入指令合集第 11 节，未移动或改写第 10 节的手动抓取流程。

## 85. 2026-10-15 实时刷新、最近半径记录及独立只读平面标定入口

用户要求刷新外置画面。补充 S / 已核验进程 SIGUSR1 按需保存实时帧及元数据，不增加线程或逐帧存图。实际请求得到第 2933 帧，读取时间距请求约 -58.5 ms、收到样张时帧龄约 112 ms，窗口保持运行；该实时图已能看到瓶底和部分桌面。相机样张可能早于按键几十毫秒，元数据与请求时间应按限定新鲜度核对，不能要求每个实时截图都严格在按键之后采集，也不能把启动首帧当成当前图。未经处理器就绪核验，不向旧程序发送 SIGUSR1。

一次 X11 按窗口名取图未及时返回，已中断这个只读辅助命令，没有把它当成成功截图；后续直接从采集主循环请求真实帧。部分旧只读预览按 Ctrl+C 后 RKNN 返回 None 或需等待退出；只按已核验身份停止对应相机进程，不据此断言舵机、相机或 NPU 硬件故障。实际持续预览的帧序号与 CPU 时间继续推进。

用户回复 000 回转中心到最近抓取点的水平距离为 **10.5 cm**，新外置映射按该操作者测量来源记录最近半径；结合原 10.5 cm 行程，派生最远半径 **21 cm**。这项记录不修改原点位、关节 PWM 标定、手眼、TCP 或限位，也不是旧 FK 计算值。旧配置的 000 实测映射（1500=0°、2233≈90°、767≈-90°、增加 PWM 向左）只读复用，不使用存在偏差的肩肘 FK 推算新范围。

新增 `external_plane_map.py`、`tools/calibrate_external_plane.py`、`tests/test_external_plane_map.py` 和 `scripts/run_external_plane_calibration.sh`。工具完全不导入机器人传输：A4 后短边中点对应最近点，长边向前，按后左/后右/前右/前左/中心点选。固定 960×520 点选画布明确换算到原图像素；光流跟踪五点，检查图像新鲜、相机/纸未移动，至少 15 帧/1.5 秒，中心作为四角之外的独立检验点，误差最多 4 mm，2 像素造成的平面偏差最多 8 mm。只有通过后按 S 才保存新的平面数据及真实参考图，不覆盖旧文件。

USB 帧时间另作 60 帧只读诊断：OpenCV 4.2 V4L2 `CAP_PROP_POS_MSEC` 值与主机单调时钟一致，全部严格递增，读取时帧龄 32.9～43.0 ms；并核对 OpenCV 官方 4.2 源码，该值来自最近出队帧的 V4L2 时间戳。新标定器拒绝缺失、零值、重复、反向、其他时钟域、过期或未来帧；普通预览中的读取返回时间不被填作传感器采集时间。

新增 12 项平面/时间戳回归，与此前相机源 10 项合计 **22 项，0 failures/0 errors，物理串口调用 0**。覆盖原点/中点/端点、扇形径向距离与前向坐标的区别、范围外不钳入、标定四角外拒绝、相机与依赖变更、独立检验超差、俯视不足导致像素误差过大、交叉/共线角点、一般投影变换、错误/重复/过期时间。只消除 1e-9 cm 级浮点端点舍入，不以物理容差扩张抓取范围。

纸面标定输出明确 `motion_ready=false`、`bottle_validation=[]`。即使四角通过，也仍需同一瓶子近/中/远和左右不对称位置验证，避免错误左右/前后对应及框底偏差；新自动控制、全扇形覆盖和实机夹持均未宣称完成。A4 凸四边形之外不会外推为可抓取位置，扩大扇形需要更大实测区域。

用户正在准备纸面标记。已切换并实际启动只读标定窗口，初始 PID 8607，只占外置图像节点 `/dev/video6`，串口无占用，尚未产生 `external_bottle_plane.json`。窗口等待操作者正确点选五点并通过检查；此 PID 仅为记录，后续必须重新核对。新软件逐文件部署前增量备份；指令合集第 11 节补充标定用法，原 8 个功能文件及 23 个追踪冻结文件仍匹配。本轮没有真实机械臂运动授权或运动。

## 86. 2026-10-15 继续核对掉电后状态，补充独立瓶子位置验证，待现场摆纸

重新连接后，原只读标定 PID 8607 仍运行，外置 1908:2310、D435 和 CH340 都在，串口无占用，`external_bottle_plane.json` 不存在。用户说明刚才机械臂掉电，之前操作未按 S；本轮不把未保存的操作当成有效标定。用有 6 秒超时的 FFmpeg X11 屏幕采集实际查看 NoMachine，窗口状态为 `Click REAR LEFT`，没有点选标记；画面能看到瓶底，但桌面视野较窄，没有完整五点标记纸。将已核验标定窗口移入完整桌面范围，没有改变相机、机械臂或图像坐标。

21:17 独占 CH340，以底层精确 PRAD 白名单重新查询两组六轴：`[1500,790,2400,2382,1500,1112]`、`[1500,789,2400,2383,1500,1112]`，每组约 0.57 秒、全部为当组真实回包，符合原最近开爪观察容差。共 12 条查询、0 条运动，没有自动恢复、初始化、开爪或抓取。回读完整只证明这两次查询，不能代替之后启动时的新检查。

补充独立 `external_bottle_validation.py`、`tools/validate_external_bottle_plane.py`、测试与 `run_external_bottle_validation.sh`，复用当前 USB 采集和原 YOLO 模型，不导入机械臂传输。只有先保存有效纸面文件和参考图，才能开始瓶子验证；相机身份/尺寸/安装标识及原手工源文件、点位表、默认配置的哈希必须一致。参考图五点必须继续可见且未移位，不能将移动后的相机套用旧平面。

验证瓶底中心在最近点前方 0、5.25、10.5 cm，以及前方 5.25 cm/向机械臂左侧 5.25 cm 四个独立物理位置。三个共线点不能替代非对称点的方向检查。YOLO 初始样本必须为单一 bottle、分数至少 0.45，瓶底和两侧完整；允许瓶盖出画，因为本入口使用的是已测支撑平面的瓶底锚点。至少 15 个新帧、1.5 秒，最大间隔 0.3 秒、像素抖动 2 px、平面抖动 4 mm；与人工摆放点误差超过 5 mm 则拒绝保存。没有将低分 cup、残缺瓶底、旧图或指定目标值当成实测位置。

瓶子验证单独保存，绑定平面文件 SHA-256；相同点拒绝覆盖，变更平面、相机或原手工依赖则拒绝混用。四点齐全仍为 `motion_ready=false`，不会因此启动运动。新增 12 项回归与相机源/平面测试共 **34 项、0 failures/0 errors、0.226 秒、物理串口调用 0**；脚本语法和新增 Python 编译通过。测试覆盖裁盖允许、瓶底/两侧截断拒绝、双瓶歧义、静止新帧要求、旧图/断帧、缓慢漂移、非对称点不可省略、左右颠倒、位置误差、数据哈希绑定、伪造几何/不稳定记录、重复样本不覆盖及缺少平面时不开硬件。实际瓶子四点采样尚未进行，不把模拟测试写成现场位置验证。

用户随后明确暂时无法摆放标记纸或调整外置相机。因此保留这一现场前提，不编造点位、不再追加摆放请求；完成软件备份部署后恢复原独立只读 YOLO 预览，自动抓取继续禁用。D435 安装、中间观察姿态、原手动输入抓取和原持续追踪保持不变；新的外置运动协调流程及完整实机演示尚待有效现场标定后继续。本轮测试、截图及新 PRAD 证据在 `restore-backups/external-usb-20261015/`，部署前做时间戳备份并同步三份摘要中的说明哈希，继续核对原 8 文件及 23 个追踪冻结文件。

## 87. 2026-10-22 原追踪只有画面：启动姿态不符；单次恢复因起点改变在发送前停止

用户报告执行 `run_bottle_tracking.sh` 只能看到 YOLO、不再跟随。连接 `10.78.139.224` 后核对：D435 与 CH340 在线，默认配置 SHA-256 仍为 `d8eeeb0ed211ab89673d9da76331f25aa0f1ef0d3695907c4b038419916c2e51`；23 个追踪冻结文件均匹配。原启动器仍指定 `--mode track --dry_run false --enable_arm`，没有被改成只读或模拟模式，本轮不修改原追踪及手动抓取源码、点位、限位、标定。

19:30:35 这次日志 `debug_logs/track-window-20261022-193035/` 有瓶子检测、反复丢锁与重新获取，但没有 `TRACK_STREAM_WRITE`。其退出前 `latest_debug.jpg` 显示上电直立回读约 `[1500,1504,1500,1500,1500,1500]`、`CTRL 0.0 Hz`；原追踪要求夹爪已经打开到 1112，不自动初始化，003 从 1500 进入原 500～1100 追踪范围也不能一步跳过 60 PWM 上限。画面与识别正常不代表姿态检查通过。历史 10 月 14 日日志另有 001≈2295～2298 超过旧追踪 2233 上限的明确拒绝，不能将手动抓取检索态与旧追踪观察态混用。

19:36:45 独占 CH340，精确 PRAD 白名单取得两组新完整 `[1500,2296,2450,910,1500,1700]`，每组约 0.56 秒，12 条查询、运动 0。此时机械臂是手动抓取检索夹紧态，001 已高于原追踪上限，005 也不是 1112；不改安全限位绕过。用户确认瓶子已取下／支撑后，在工程外准备一次恢复旧观察态 `[1500,1909,1968,620,1500,1112]` / 5000 ms 的精确包审计入口。7 项隔离模拟通过、物理串口打开 0，覆盖正常到位、起点改变零运动、夹爪未到精确开爪值、回读缺轴以及重复/PDST/其他运动禁止；主项目没有加入自动初始化。

用户随后授权这次恢复及检查通过后的原持续追踪。但执行前的新六轴已变成 `[1500,739,2067,2138,1500,1632]`，与获确认的检索起点不同，审计入口在发送前停止：仅 6 条 PRAD、`motion_attempts=0`，没有恢复、开爪、PDST 或启动真实追踪，也未自动重试。之后读取日志，板端另有 `manual-distance-20261022-194043` 的 5 cm 流程完成记录，紧接着 `manual-distance-20261022-194123` 的新 5 cm 流程停在 CLOSE：目标 1700、回读约 1640，未执行抓回。这些是另外运行的手动流程，不是本轮恢复入口发出的动作。

检查时还看到另一个附带 `--dry_run true --no_show` 的追踪进程；它属于模拟且没有显示窗口，不能将其当作普通启动命令已恢复真实跟随的证据。本轮未启动该进程，后续切换前仍需重新核对进程身份及设备占用。

用户最终明确“仍夹着瓶子，先不执行恢复”。按此保持姿态，不开爪、不继续恢复或启动真实追踪。下一次需先确认瓶子已取下或可靠支撑、重新取得完整实际状态，再针对该起点准备并确认恢复路径；不得沿用本轮已失败结束的单次授权或直接执行工程外旧恢复入口。原追踪要求的旧观察态与手动抓取检索态区别已写在指令合集第 4/7 节，本轮不重复改写使用方法。

本轮代理实际只发送 18 条 PRAD、0 条运动。板端证据为 `~/restore_backups/tracking-resume-20261022-193546/`，本地为 `D:\Agent\restore-backups\tracking-resume-20261022\`，包含当次日志/旧窗口截图、新原始回读、7 项隔离结果及零运动恢复审计。报告更新前备份并同步三份部署摘要，原 8 个功能文件和 23 个追踪冻结文件继续保持原字节。

## 88. 2026-10-22 原视觉追踪实机恢复：回旧观察姿态并使用当前 NoMachine 会话

用户要求专注恢复原视觉追踪，随后明确瓶子已取下／支撑、手已移开。新两组只读为 `[1500,741～743,2067,2138,1500,1644]`，仍在约 5 cm 伸出位置。另核验并停止旧的 `--dry_run true --no_show` 模拟追踪进程，释放相机，没有向该进程或机械臂发送位置指令。

工程外 `restore_tracking_from_reach.py` 复用原手工点位表、回程和逐轴时序：先仅 005 开到 1112/1800 ms，原四段回撤各 1250 ms 到最近姿态，再 5000 ms 回检索开爪态，最后 5000 ms 到旧观察 `[1500,1909,1968,620,1500,1112]`。原 120 PWM 回撤单步、完整新 PRAD、已有到位门槛保持不变；仅最后观察态使用既有的 620 腕部值，不扩展手工点位或追踪限位。每阶段的实际逐轴帧先完整核对、按顺序只允许发送一次，拒绝重复、未知运动和 PDST。7 项隔离模拟通过，物理串口调用 0；测试包装一度把 `#005PRAD!` 误当开爪后处理，已修正为完整运动帧匹配并重新通过，真实执行前没有因此发送运动。

用户确认完整回程、肩肘腕及线缆路径安全、可现场急停，并授权恢复后启动原持续追踪。本次七阶段全部通过，实际发送 **37 个运动帧**、无重发、无 PDST；最后实测 `[1500,1918,1983,620,1500,1112]`，不是以目标值冒充反馈。阶段标签继承的 `RETURN_CLOSED` 在本恢复包装中实际所有目标 005 都已替换为 **1112 开爪**，没有闭爪动作。

首次从 SSH 启动时沿用了历史 `DISPLAY=:0`，D435 与 NPU 启动后卡在首次窗口调用，最新图和控制日志均不再更新，**0 条追踪修正**。排查实际桌面发现两个会话：旧物理 `:0` 的 `xwininfo` 超时；当前 NoMachine XFCE 会话为 **`:1001`**，查询正常返回。核验该卡住进程没有运动记录后结束它，仅修复启动环境到当前桌面、运行原脚本，没有再次发送机械臂恢复指令，也没有把故障窗口的首帧当成实时图。

原脚本以真实模式、无限时长在 `:1001` 正常运行，目录 `debug_logs/track-window-20261022-200343/`，检查时 Python PID 14843；后续须重新核对 PID。**20:07:07 核对已有 163 条 `TRACK_STREAM_WRITE`，全部 simulated=false，0 条 TRACK_IO_FAULT/RUNTIME_ERROR**；运动记录仅含 000/003 和固定 004=1500、100 ms，未含 005 闭爪或其他轴动作。实际回读 000 为 **1225～1600**、003 为 **570～1003**，两轴都已变化；最新图龄约 0.69 秒，最后记录约 YOLO 9.6 FPS、实际控制 2.8 Hz。目标偶发被模型误归其他类别时仍按原逻辑停发并重新锁定，不宣称始终无丢锁或恒定 14 Hz。

实际查看的最新画面可见瓶子绿框、中心连线和 `REAL ARM`，窗口持续刷新。用户随后现场确认“画面实时，左右和上下都能跟随”。原持续追踪保持运行直到操作者 Q/Esc/Ctrl+C 或关闭窗口，没有启动抓取或添加总时限。源码、点位和原控制行为保持原样；指令合集第 4 节仅补充“使用当前 NoMachine 显示会话”的提示，避免 SSH 沿用过期 DISPLAY。今后重新上电或运行手动抓取后，仍须安全恢复第 7 项旧观察开爪态，不能把检索夹紧态直接用于旧追踪。

本次回程审计、7 项测试、显示会话切换记录及实机追踪证明保存于原 `tracking-resume-20261022` 资料目录。报告和指令说明同步前增量备份并更新三份部署摘要，原 8 个功能文件及 23 个追踪冻结文件保持原字节。本节是第 87 节暂不恢复状态之后的新授权实机结果。

## 89. 2026-10-22 手动抓取闭爪偏差导致停止：限定放宽 005 闭爪验收范围

用户报告刚执行手动抓取后，夹到瓶子便停住，并要求提高相关容错。实查最新 `debug_logs/manual-distance-20261022-202119/`：距离 5 cm、方向 1500，完成最近变形及四段接近后，CLOSE 的 005 指令 1700、实测 1642，偏差 58 PWM 超过原 ±10；同组六轴为 `[1500,740,2067,2138,1500,1642]`，未发送 RETRACT 或 RETURN。此前 19:41 另次回读 1640，后续只读见过 1632；停止原因确为这一轮闭爪验收，不把它归因于硬件故障或总时长。检查时原追踪及抓取进程均已退出，串口无占用；该记录不代表后续仍无占用。

按本次明确的软件修改授权，在独立 `tools/manual_distance_grasp.py` 增加目标 005=1700 时的非对称回读范围 **1620～1710**：允许最多 80 PWM 未走满，正向仍最多 10。相同范围用于 CLOSE、后续闭爪保持回撤/折回/居中及只读到位确认；不提高 1700 指令、不修改 1112 开爪 ±10、其他轴门槛、实际单步 120、点位、零点、标定、固件、逐轴时序或公共驱动。缺回包、过期/模拟反馈、其他轴超差、范围外夹爪仍停止，无自动重发。可接受夹爪偏差与肩肘腕暂时超差并存时，仍仅对移动关节沿用原最多 3 秒、连续两组新完整读数的只读确认，不发送纠偏。

验收日志保留原始 mismatch 和新增各轴上下界；成功摘要 `final_pwms` 改为最后完整真实回读，新增 `final_target_pwms` 单独记录命令，避免容差通过后以 1700 冒充夹爪实测。完成状态仍是 `cycle_command_confirmed_grasp_unverified`，不把电机回读当作夹持或位置成功的证据。

部署前备份 `~/restore_backups/gripper-close-tolerance-20261022/before-20261022-203035.tar.gz`，本地对应 `D:\Agent\restore-backups\gripper-close-tolerance-20261022/before/`。隔离复制板端实际模块及配置，全局禁止物理串口构造；共 **143 项（手动 64、独立视觉 64、串口回读 15），0 failures/0 errors，4.356 秒，物理串口尝试 0**。新增测试覆盖距离 0/5/10.5、方向 1500/1200、六种闭爪回读的 36 组完整抓取与倒序抓回，1620/1710 边界，1619/1711/缺回包停止，其他轴原门槛、数据真实性和肩部延迟确认。首次测试的隔离串口替换方式影响旧视觉测试的类属性访问，另有新增负例异常文字断言过窄；改正测试包装与断言后完整通过，未因此发送物理运动。

逐文件同步手动源码、测试、手动说明、指令合集和本报告，并更新三份部署摘要及本次专用清单。此为用户授权的手动模块变更，原保护清单中的这三份手动文件更新基线，其余五份保持原字节；23 个原追踪冻结文件保持不变，不重写已有视觉标定依赖哈希。共享手动模块的独立视觉入口仍受其原标定检查约束，不因此变成可自动抓取状态。

本次只做日志检查、软件修改和隔离验证，**没有新的真实机械臂动作**，也没有重新执行整套抓取。新范围能消除本次 58 PWM 闭爪偏差这一停止条件，不能保证任何姿态或物体均可完整抓回；新的实机完整流程尚待验证。当前可能仍持瓶，普通入口前置恢复会开爪，不直接重跑。任何持瓶回程须重新核对当前完整状态，并按既有规则取得该路径现场确认。

## 90. 2026-10-22 继续独立视觉朝向抓取：补齐外置固定相机协调，实测映射仍待完成

用户再次要求最近变形姿态观察、只转 000 朝向瓶子、进入最近点前方 0～10.5 cm 且静止后调用手工流程，明确不影响原手工入口。重新连接后确认 23 个原追踪冻结文件和第 89 节部署基线匹配；D435 与 CH340 在线，外置 1908:2310 不在线，无抓取/跟踪/相机程序和串口占用。`visual_manual_reach.json`、`external_bottle_plane.json`、`external_bottle_validation.json` 均不存在。旧 2026-07 固定观察态相机报告不适用于当前最近姿态，不用其代替新距离映射。

21:15 取得两组完整真实 PRAD 均为 `[1500,2295,2450,910,1500,1634]`，12 条精确查询、运动 0，实物是否夹物仍待现场确认。现处检索夹紧态，不自动开爪或恢复最近姿态。随后复用原独立 D435 只读入口采集 60 个新帧，8.534 秒、平均推理 45.477 ms、bottle_frames=0、有效深度 0，72 条 PRAD、运动 0；状态 WAIT NEAR，不是原持续追踪程序。只证明当前没有检测结果，不能断言画面中绝对无瓶子，未发送真实跟随。

新增四文件：`external_visual_grasp.py`、`tools/external_visual_grasp.py`、`tests/test_external_visual_grasp.py`、`scripts/run_external_visual_grasp.sh`。复用外置 USB、原 YOLO/关联、实测平面与瓶子验证，只在独立协调器接入原手工规划和驱动，不修改手工源码、测试、启动器、点位、配置或原持续追踪。实机程序默认 PRAD 底层白名单只读；`--check_config` 不开相机/NPU/串口；`--execute` 显示新六轴并要求本轮 yes 后，必要时转到最近开爪姿态，再观察和触发一次抓取。

观察只发 000，每步最多 20 PWM/100 ms，800～2400；其他轴完整回读但不发调整。距离按固定相机测得平面位置与用户实测最近半径 10.5 cm 计算径向偏移，范围外不钳入，标定凸四边形外不外推。位置四点验证不完整时仅在有效平面内朝向，不触发抓取。静止需 15 新帧/1.5 秒、像素与平面波动限制，通过后直接复用最近姿态之后的手工点位；不调用会先恢复检索并开爪的普通手工 CLI，不重复最近变形。

固定相机瓶底锚点允许瓶盖出画，瓶底/两侧不明确、双瓶或低分不建立新的抓取位置。每个接近及闭爪动作发送前，通过线程安全 guard 重新检查同一目标新图、原平面参考和位置未偏离静止锁超过 4 mm；腕部相机距离不参与此分支。闭爪后倒序抓回和居中仍沿原点位，不要求瓶子还停在桌面原位置。所有原硬限位、120 PWM 实际单步、完整新 PRAD、手工闭爪 1620～1710 等门槛保留，缺回读/超差停止，不自动重发、续行、PDST、松爪或另加抬升。没有总流程时限。

在板端实际依赖的隔离复制工程中，全局禁止物理 Serial 构造，共 **201 项、0 failures/0 errors、4.760 秒、物理串口尝试 0**：新增协调 24、外置相机/平面/瓶子验证 34、既有独立视觉/手工/串口回读 143。覆盖六组距离/方向完整抓回模拟、唯一 000 指令、远近/平面外/底座范围限制、目标移动/换身份/失锁、旧图/断帧、缺轴/姿态异常、失败立即停止、真实依赖变更及配置检查不开硬件。首轮发现缺轴会先在旧辅助函数取 ordered 时抛 KeyError，新协调器已先验证六轴完整并明确停止；另修正一个越出画面的测试样本，使之实际测试“画面内但平面外”，再完整通过。

部署前备份及全部证据为 `~/restore_backups/external-visual-grasp-20261022/`，本地对应 `D:\Agent\restore-backups\external-visual-grasp-20261022/`。仅部署四新增文件及报告、指令合集第 11 节、外置说明三文档，更新摘要；第 10 节手动说明、手动八份保护文件和原追踪 23 文件保持原字节。未创建或改写任何实测标定数据，未把旧采样的依赖哈希改成通过。

当前外置相机缺失及实际位置标定未完成仍是实机阻塞。已向用户确认今天能否连接并摆纸，软件工作独立继续；本次没有运动授权，也没有真实机械臂运动。新入口已经完成软件协调与模拟，不宣称实机视觉自动抓取完成。下一步需要相机实际连接、纸面与瓶子位置验证，然后针对当次姿态和全路径取得现场确认后试一轮。

## 91. 2026-10-22 用户明确仅有 D435：回到中间观察态验证的准备

用户答复“目前只有 D435”，因此后续当前路线回到现有 `run_visual_manual_grasp.sh`，新增外置协调入口仅留作独立备用，不要求用户必须先接外置相机。原 D435 入口观察只动 000，具备范围/静止锁后复用手工点位的协调；缺有效距离表仍不能自动抓取。没有引入旧 FK 或以相机深度冒充手工厘米数。

实际查看本节只读样张，右侧近距离瓶身模糊且被画面边缘截断，模型 60 帧未输出 bottle。图像采集正常，不把“没有检测结果”误写成“相机无画面”，也不单凭这张检索态样张判定中间观察态一定可见或一定不可见。需要先在用户指定的中间姿态重新看真实视野，不能通过降低 170 mm 可靠深度下限伪造近场距离。

工程外准备 `~/restore_backups/external-visual-grasp-20261022/d435_yaw_only_audit.py`，默认只运行模拟，`--execute` 才进入实时入口。审计只允许精确 PRAD、一次检索夹紧态到中间开爪态的六个已知逐轴帧（整段 5 秒，小幅轴时长取自本段新完整回读），之后仅 000 在 800～2400 内、每步最多 20 PWM/100 ms。禁止 003 跟随、接近、闭爪、抓回、重复初始化、组合未知帧、PDST 或 ARM_V2 握手；不改项目源码。第一组及发送前回读必须符合已核对的 `[1500,2295,2450,910,1500,1634]` 附近起点，反馈过期/偏差则拒绝继续，不用上次指令值当实测。

7 项隔离模拟通过、物理串口构造 0，覆盖初始化及仅 000 跟随、精确 PRAD、起点变化、未知/越步/错误时长、非零轴运动、重复初始化、过期反馈拒绝。已向用户发出本轮动作范围和现场安全确认，要求瓶子先取下或支撑、手移开、路径和线缆无干涉且可急停；**本节记录时尚未收到本轮确认，未发送任何真实运动**。下一步仅在新确认及新状态检查通过后恢复并核对 D435 视野，不因默认工程外入口存在而自动运动。

## 92. 2026-10-23 两段恢复已实机通过，D435 仅 000 跟随等待瓶子可辨识画面

第 91 节后用户已授权一次检索态恢复与仅 000 跟随。但 10 月 22 日执行在第一组 PRAD 时读到 005=1646，工程外审计仍将旧实测 1634 当作 ±10 的起点而拒绝；审计文件确认为 queries=6、motion_frames=0、initialization_frames=0。未到输入确认和发送阶段，未执行恢复。审计现改用已有闭爪目标 1700 对应的 1620～1710 验收，不以旧实测作为新目标；新增边界回归，8 项通过，未改变手工入口的门槛。

10 月 23 日重新连接时板端已重启，两组新完整 PRAD 都为 `[1500,1501,1500,1500,1500,1500]`，12 条查询、0 运动；与昨天检索夹紧起点不同，未使用旧授权直接运动。新工程外 `d435_upright_to_yaw_20261023.py` 准备两段各 5 秒的已知姿态：直立到检索开爪，再到中间开爪；之后仅 000、每步最多 20 PWM/100 ms、800～2400。新路径另有 3 项模拟，与修正后的审计 8 项共 11 项，全局禁止物理串口构造，全部通过。

用户随后明确授权本轮两段恢复及仅 000 跟随，确认无悬空物、路径及线缆安全、可急停。第一段完成后真实回读约 `[1500,2296,2450,910,1500,1112]`；第二段 `OBSERVE_NEAR_OPEN` 六个逐轴帧完整写出并到位，实际 `[1500,787,2400,2381,1500,1112]`，001/003 在既有 35/20 门槛内。002 小幅变化沿用 660 ms，其余该段为 5000 ms；整段仍等待 5 秒。没有接近、闭爪、抓回或 PDST。

实际 NoMachine `DISPLAY=:0` 本日查询正常，D435 和 NPU 启动成功。运行目录 `~/restore_backups/external-visual-grasp-20261022/d435-upright-yaw-20261023-183413/`；图像从检索阶段曾检测到 score≈0.808 的瓶子，恢复中间姿态后尚无稳定锁，核对时无 YAW_FOLLOW 指令。截图 `d435-near-live-20261023.jpg` 显示真实窗口及瓶身：瓶顶、瓶底均出画，瓶子很近且占据大部分图像。不能把此时 NO BOTTLE 写成没有相机画面，也不以局部瓶身强行生成新抓取距离。

已请用户先把瓶子摆远一些、整只瓶子入画，先验证已授权的仅 000 跟随，再判断中间姿态下的可抓范围成像。记录时窗口继续保持运行，尚待用户摆放反馈；不宣称实际跟随或自动抓取已完成。底层白名单始终禁止接近、闭爪和抓回，即使原独立入口控制台提示包含完整流程，也不代表本轮扩大授权。D435 距离表仍缺失；有效范围测距和新的抓取动作尚待后续验证与授权。

手动抓取代码、点位和脚本、原持续追踪未修改。本日工程外审计及真实证据沿用 `restore-backups/external-visual-grasp-20261022/` 目录；后续须重新核对状态，不能将本节历史回读当成当前姿态。

## 93. 2026-10-23 仅 000 跟随已产生真实双向修正，修正工程外时长衔接

用户移远瓶子后，第 92 节那轮出现稳定关联，真实 000 从 1500 到 1481、1469，两次 100 ms 回读通过；下一次目标 1465 因手工适配器对 4 PWM 自动缩成 T0040，被工程外固定 100 ms 白名单在实际发送前拦住。本轮停止，无自动重试，未发这条 40 ms 指令。不是硬件失联，也没有放宽审计来接受更快动作。

仅在工程外新入口增加 `YawTimedAdapter`，在 000 单轴、请求 100 ms 的条件下保留准确 100 ms，不改手工驱动的短时策略。4/20 PWM 的模拟命令均为 T0100，连同新路径模拟 4 项通过；原审计另有 8 项通过。添加 `--follow_only` 从已完成的最近姿态启动，底层只放行 PRAD 和 000 的受限修正，禁止再初始化、接近、闭爪和抓回。源码为 `d435_upright_to_yaw_20261023_fixed.py`，旧实机版本单独保留。

用户另行明确授权仅 000 继续跟随。新启动实测 `[1469,787,2400,2381,1500,1112]`，未重做恢复；运行 `d435-follow-only-20261023-183932/`。核对时 **31 次真实 YAW_FOLLOW 全部通过，仅 #000PxxxxT0100!，0 条未知/失败命令**，000 回读范围 **1447～1554**，最新一组 `[1451,787,2400,2381,1500,1112]`。小于 100 ms 的误缩短已在这轮实际小步修正中消除，肩肘腕和夹爪没有运动指令。窗口此时仍运行，操作者 Q/Esc/Ctrl+C 可阻止后续指令；这是核对时状态，不能永久假定进程存在。

实机证据 `follow-proof-20261023.json`，原始事件及串口回读在该运行目录，显示与拍摄仍为 NoMachine/D435。已请用户核对是否跟随其指定瓶子，并确认能否开始近/中/远三点只读距离采样；尚未收到该反馈时，不宣称实际目标身份已经由操作者确认。没有有效距离采样表，因此新一轮自动视觉抓取及抓回仍未验收，尚未发送任何接近或闭爪指令。手动入口与原持续追踪继续保持原字节。

## 94. 2026-10-23 操作者确认跟随正确，开始 D435 三点只读采样，0 cm 未通过

用户明确回复“跟随正确，可以开始距离采样”，确认了第 93 节实机跟随目标。核验 PID 5830 的完整命令为已知工程外 `--follow_only` 后，以 SIGINT 停止跟随并等待当前一步结束，保持当时姿态，没有恢复或 PDST；最后一条回读约 `[1424,787,2400,2381,1500,1112]`。最终跟随日志累计 100 个仅 000 运动帧，3520 个图像帧、2043 帧有 bottle、373 帧有效深度，平均推理 28.942 ms；有效深度来自此前较远的跟随观测，不能当成近点测距。

只读 `--calibrate_distance_cm 0` 已启动，底层仅精确 PRAD。用户确认同瓶放到当前方向最近抓取点、同一支撑高度且手移开。实际截图 `zero-screen-20261023.jpg` 显示近点瓶身模糊、右侧及上下大幅截断；此采集共 1318 帧、bottle_frames=0、valid_depth_frames=0、1104 条 PRAD、运动 0，没有保存样本，`visual_manual_reach.json` 仍不存在。没有为了完成三点而将附近其他距离或背景深度填作 0 cm。

上述跟随及近点程序在发送 SIGINT 后退出时，RKNN 调用返回 None，摘要 reason 记为 `RKNN inference returned None`；保留原日志，不将此状态自动解释为舵机/相机硬件故障，也不伪写成采样成功。停止后核对串口已释放，切换到独立 5.25 cm 只读采样窗口；机械臂、D435 和底座方向不变，没有重新运动。

已请用户沿当前抓取线将同一瓶子前移 5.25 cm，保持支撑高度并移开手，暂不按 S；本节记录时等待该摆放确认。后续还需核对 10.5 cm。若近点持续无法可靠成像/测距，原三点距离表不能启用，须依据实测说明成像限制，不能把远处跟随成功等同于近场可自动抓取。手动抓取、原追踪及安装几何保持不变。

## 95. 2026-10-23 改进近场 YOLO 输入，同帧验证通过，10～11 cm 稳定性仍不足

用户改为要求提高近距离识别，并报告原临界距离约镜头前15.5 cm。停止明确识别的5.25 cm只读采样进程，未保存该点；这轮改做 RGB 识别诊断，不再把当前瓶子位置标成5.25 cm，不发送机械臂运动。

新增独立 `near_bottle_detection.py`、`tools/d435_near_bottle_preview.py`、对应7项回归和 `run_d435_near_bottle_preview.sh`。将真实图像居中放入灰色画布后复用原640输入RKNN模型，增大近景目标周围上下文；不生成被截断的瓶盖或瓶底。输出框减去填充偏移、裁到真实图像，填充区中心目标拒绝，保留原始类别及分数。每个正常运行帧仍只做一次推理；多比例对比仅限显式诊断的前30帧。预览完全不导入机械臂传输、不打开串口，可用1/2/3/4键比较1/1.5/2/2.5倍。

第一批同帧30组、显示阈值0.25时，原输入1/30、1.5倍30/30、2倍25/30。用户确认瓶子位于其测得约15.5 cm临界位置后重新取30组，同阈值下原输入0/30、1.5倍23/30、2倍29/30；第一组真实瓶身框分数从原0.234提高到2倍0.823，框映射仍指向同一前景瓶子。选用2倍作为独立视觉入口及预览默认，不整体降低识别阈值或替换模型。

仅修改独立 `tools/visual_manual_grasp.py` 接入 ContextDetector，提供 `--near_context_scale`（1～2.5，默认2）；输入比例加入相机身份，距离采样表不允许混用不同比例，已有可靠深度170 mm下限、完整新距离锁和运动条件保持。手工抓取源码/测试/脚本/点位和原持续追踪23冻结文件不变。共享原 RKNN 检测器不改。更新独立视觉模拟器，使其按真实输入尺寸返回填充坐标；151项隔离回归通过，4.608秒，包含默认近场与原输入两种完整流程模拟、坐标/类别不变、无真实像素区域拒绝、手工和串口回归，物理串口构造全局禁止。

用户随后报告约10～11 cm绿框较稳定。取实时截图时旧预览未及时响应，拒绝将旧inspection当新样本；对无串口的已知预览进程发送SIGINT后仍未退出，再核验命令后仅结束该相机进程并重启。新采集10～11 cm第一批30帧，三个比例在0.25下均0/30，与用户观察不同，因此不将该距离写成已稳定。固定该批单张真实图像另比较更大留白，2.5及3倍确有约0.50/0.51的bottle检出，说明仍有可改善但依赖图像姿态；未把 wine glass 或 cup 强改为 bottle。

随即对新30帧再测1/1.5/2/2.5倍，在0.25下分别0/30、4/30、11/30、7/30。保留这一失败/有限改善证据，不挑选单帧宣称10～11 cm稳定成功。预览可手动比较2.5倍，但默认仍2倍；识别更近已有偶发检出，可靠最短距离尚未确定，需更多不同角度/光照的实物验证，不能仅凭预处理保证。未降低深度下限、未创建虚假距离表、未执行自动抓取。

全部对照数据在 `near-preview-20261023/`、`near-preview-155mm-20261023/`、`near-preview-user10to11cm-20261023/`、`near-preview-25-user10to11cm/`；近景截图和额外比例结果也在同一工程外备份目录。逐文件部署前已增量备份，更新独立视觉和三份说明摘要，原手动8文件及原追踪23文件重新核对匹配。当前保留只读近场预览供操作者继续观察。

## 96. 2026-10-25 新观察姿态与用户指定深度分档：本地软件完成，未部署或运动

用户将 `[1500,1909,1968,620,1500,1112]` 指定为新的侦测参考姿态，要求相机深度约25～35 cm使用手动10.5 cm、20～30 cm使用5.25 cm。进一步询问重叠区间后，用户明确选择25～30 cm用5.25 cm。因此新规则是20～30 cm（含两端）→5.25 cm，>30～35 cm（含35）→10.5 cm，其他或无效深度不抓取。此授权为软件规则修改，不是本轮实机动作授权；“原点”没有修改舵机零位、相机标定或手动点位。

新增 `arm_grasp_pipeline/depth_preset_grasp.py`、对应测试与 `scripts/run_depth_preset_grasp.sh`；独立视觉入口新增显式 `--depth_preset` 模式，原无此参数的NEAR三点表入口仍保留。新入口默认只读，变形默认5000 ms，观察仅000修正；使用通过原瓶身区域质量检查的对齐相机Z选择两个候选，不创建或复用旧 `visual_manual_reach.json`。规则、UI及日志标为 `user_depth_presets_20261025_unverified`，不冒充实测距离映射。新姿态回读肩肘腕须在5 PWM内，开爪及其他原门槛不放宽；修复视觉公共检查中缺轴时先调用 `ordered()` 造成KeyError的问题，使缺轴明确停止。

新姿态腕部620不能直接接旧手动NEAR之后的接近步骤。触发后保持当前000先折回检索开爪，再复用原手动 `NEAR_OPEN` 及后续接近、1700闭爪、倒序退回、检索夹紧与居中；原手动源码、点位表、脚本和原持续追踪未改。折回、最近变形、接近及闭爪前均核对新鲜同瓶RGB；首次动作前还复核静止点。腕部移动后不再刷新相机深度或换档，若变形失锁则停止，不绕过检查。深度跨30 cm选中不同档位时清空静止计时，不能用2 mm边界抖动凑成静止触发。

工程外隔离副本测试最终167项通过，0 failures、0 errors、4.873秒，物理 `serial.Serial` 构造全局禁止且尝试次数为0。包含原近场、视觉、手动、串口151项及新增16项，覆盖完整新入口两档、重叠优先、范围外/无效深度、只读零运动、错误姿态、仅000、换档重计时、每步故障不重试和折回后失锁阻止下一步。Python编译、shell语法及两模式无硬件配置检查通过。比较本轮开始时109个现有pipeline/scripts源码与配置哈希，仅视觉公共模块、独立入口及其测试3个现有文件发生变化，其他106个不变，无删除；手动源码SHA仍为 `e76749c7271696b44a9ab26842e16969591268ef60a117eec72ded1331179641`，手动启动脚本仍为 `ef70dc52a0f34312bdb98ff36055a025d43cfce4e755241e2377ee7c3d56e580`。

备份、隔离副本、测试脚本、原始测试日志及摘要位于 `D:\Agent\restore-backups\depth-presets-20261025\`。说明已写入指令合集第7/11节及 `arm_grasp_pipeline/docs/DEPTH_PRESET_GRASP.md`。本轮没有SSH连接、板端部署、真实相机/串口打开或任何运动；深度档位与实物位置的对应、折回及最近变形的路径和同瓶可见性均尚待现场验证，不宣称完整实机抓回已完成。

## 97. 2026-10-25 深度分档入口已部署；先完整恢复，再启动D435

用户进一步要求部署到香橙派，启动顺序固定为先恢复 `[1500,1909,1968,620,1500,1112]`，5000 ms阶段，随后再开启D435。已修改真实模式：终端显示当前完整六轴、取得本轮 `yes` 后，恢复包括000回1500在内的完整参考姿态；新回读通过后才 `source.start()`。已符合参考姿态则跳过重复发送。恢复失败、缺轴、未通过新姿态检查或取消确认均不启动相机、不进入抓取。默认不带 `--execute` 仍为只读，绝不恢复或运动。

后续仍仅000朝向，20～30 cm（含30）选5.25 cm，>30～35 cm（含35）选10.5 cm；重叠区间遵照用户此前明确答复。完整锁定和静止门通过后，先折回当前方向检索开爪，再必经最近开爪，复用手动点位接近、1700闭爪、倒序抓回并居中夹紧保持，一次结束。变形后的同瓶身份检查保留；深度对应、路径净空及变形时目标可见性仍待实机验证，不宣称新视觉抓回已成功。

SSH重新可达，D435/CH340在线。部署前3组新鲜完整PRAD为 `[1500,1903,1983,620,1500,1112]`、`[1500,1905,1983,620,1500,1112]`、`[1500,1904,1984,620,1500,1112]`，18条精确PRAD、0运动。此状态不是新参考姿态已确认到位的证据，尤其002偏差超过新观察门槛；真实恢复后若仍不通过则停止，不放宽门槛强行开相机。当前Xorg显示为 `:0`；后续仍应继承实际NoMachine会话。

本地170项隔离回归通过（4.933秒）；基于板端原依赖的候选170项通过（7.482秒），正式部署后170项再通过（5.744秒），全部0 failures、0 errors，物理 `serial.Serial` 构造全局禁止、尝试次数0。新增验证覆盖000先回1500、恢复阶段5000 ms且先于相机启动、恢复失败不启动相机、拒绝yes零运动。Python 3.8兼容性、Python编译、bash语法、真实启动器 `--check_config` 通过。逐文件检查原SHA并备份后部署8个文件；23个追踪冻结文件全部匹配，原手动源码/脚本/点位/测试/说明均未改。写部署记录前，其余130个已归档文件哈希不变；本节仅另行追加部署证据。

正式新入口额外完成30帧真实相机只读检查：30/30检出bottle，26帧深度通过质量检查，平均推理39.541 ms，运行5.484秒、42条PRAD，0运动步骤、0运动帧。当前姿态不符合新观察门槛，显示 `WAIT RAISED`，未触发抓取；没有用目标PWM冒充到位。检查结束后相关程序均退出，相机和串口无占用。首次只读进程清单命令因Windows引号传递被拆开，误调用Viewer后已退出；随后核对无遗留进程，改用交互SSH发送后续命令。全程未发送机械臂运动、恢复或PDST。

本地备份和部署包：`D:\Agent\restore-backups\depth-preset-deploy-20261025\`；板端同名目录：`/home/orangepi/restore_backups/depth-preset-deploy-20261025/`。含原板端源码zip、部署前SHA、逐文件备份、候选包、两轮板端测试日志/摘要、PRAD与相机只读证据、`deployed-manifest.json`。板端指令合集只增量插入新模式第11节，保留板端原历史内容，没有整套覆盖本地工程。

现场确认当前夹物和完整路径后，用户在NoMachine终端启动：`bash ~/rk3588_ai/scripts/run_depth_preset_grasp.sh --execute`，输入 `yes` 才恢复并进入一次流程。代理本轮只完成部署和只读验证，未代用户启动真实恢复或抓取。

## 98. 2026-10-25 修复新分档模式恢复后被5 PWM额外门槛误停

用户报告代码未成功。读取实际运行 `debug_logs/visual-manual-20261025-101449`：已发送一次观察姿态恢复（6个单轴帧），原执行器结果ok、实际新回读为[1500,1903,1968,620,1500,1112]；随后新分档模式额外的肩肘腕5 PWM门槛因001差6而退出，frames=0，相机从未启动。这是新增检查与原执行器标准不一致，不能把本次失败归因于YOLO或深度质量，也不能把STEP_CONFIRMED写成完整自动抓取成功。

仅删除新DepthPresets.check_pose中额外的5 PWM检查，完整复用manual.check_snapshot原门槛：001/002±35、003±20、004精确1500、005开爪1112±10。000启动回中精确1500、方向范围800～2400、完整真实新回读、缺轴/过期拒绝、原步长门均保留。原手动源码、点位、脚本、容差和23个追踪冻结文件不变；原NEAR ReachMap的5 PWM标定参考检查不变。新模式是用户指定粗分档，不是三点标定，不应额外套用标定参考门槛。

补充真实1903回读回放、两层门槛一致、各轴原边界±1拒绝、恢复后相机启动及完整mock循环、超出原容差仍阻止相机的回归。本地174项通过（5.494秒），板端隔离候选174项通过（5.679秒），正式部署174项通过（5.637秒），均0 failures、0 errors，物理Serial构造尝试0。校验原SHA并逐文件备份后仅部署新分档模块、两份测试及新分档说明4文件，其他134个归档文件当时哈希不变。

正式入口随后完成90帧真实相机只读检查：90/90帧识别bottle、86帧深度合格，平均推理43.2 ms、运行9.437秒、108条精确PRAD、0运动步骤、0运动帧；不再出现WAIT RAISED，显示DEPTH 23.6 cm -> PRESET 5.25 cm。该检查验证误停消除与分档选择，不代表已真实朝向或完整抓回。退出后相关程序及相机/串口均无占用。

本地与板端备份目录分别为D:\Agent\restore-backups\depth-preset-pose-gate-20261025\及/home/orangepi/restore_backups/depth-preset-pose-gate-20261025/，保存原失败日志、原板端代码、部署前SHA、逐文件备份、候选及正式测试、只读相机证据和deployed-manifest.json。运行命令仍为bash ~/rk3588_ai/scripts/run_depth_preset_grasp.sh --execute；再次真实执行须由操作者核对当前现场并输入本轮yes，代理未重发恢复、转向、抓取或PDST。完整实机抓回仍待现场验证。

## 99. 2026-10-25 距离锁定后盲抓已部署；一次实机闭爪后回撤中因003门槛停止

用户明确要求：确认距离后不再管距离或图像，固定点位盲抓，并恢复原点后再抓一次。用户已明确确认夹物取下/支撑、路径线缆清空、手离开且可现场急停。本轮不复用10:25的旧距离：新读三组六轴约[1484,788,2400,2381～2383,1500,1112]，先执行一次5000 ms阶段原点恢复，回读[1500,1915,1983,620,1500,1112]通过原手动门槛，再开启D435并仅000朝向至1489。

原10:25失败已核实：23.5 cm锁为5.25 cm、000=1484，折回检索及最近变形通过后，被RGB失锁守卫拦住，尚未接近或闭爪。新分档run_grasp改为交接时最后一次确认新鲜目标，记录BLIND_GRASP_LATCHED，之后固定方向和点位；不再调用相机读取、YOLO或后续RGB/深度守卫。主线程保留最后图像、显示BLIND与步骤，Q/Esc/关闭窗口仍可停止后续命令；六轴、原限位/步长/到位与串口故障门保持。相机断开清理错误不覆盖已完成串口结果。旧NEAR入口视觉守卫、原手动脚本和追踪不改。

新盲抓候选本地177项通过（6.424秒）、板端隔离177项通过（5.793秒）、正式177项通过（5.714秒）。原点恢复后观察持续不触发：非阻塞只读py-spy及/proc内存采样确认valid_for_dwell=true，但静止窗只有1～4帧；质量深度稳定约0.237 m、顶部27～30 px、宽143～148 px，透明瓶底框下缘却在380～435 px跳动，导致垂直中心/框高和派生3-D Y抖动而重置计时。没有写进程内存、注入代码或改真实回读。诊断工具仅置于工程外备份目录，不装入项目环境。

代理仅暂停未触发接近/闭爪的观察进程；Ctrl+C碰到RKNN时被其包装为inference returned None，保留原summary而不伪记硬件故障或抓取成功。没有再次恢复原点或重用旧距离。新分档静止窗保留至少15新帧/1.5秒、深度4 mm、中心X与顶部Y合计4 px、宽度6%、底座2 PWM、身份与帧间隔门，不再用透明瓶底框高/中心Y判断移动；原始3-D点及波动仍如实记录，旧NEAR静止规则不变。新增keep_observation_pose仅在新真实模式、完整回读符合已恢复开爪观察姿态时保持当前方向继续采集，不符即退出，不自动恢复/开爪。默认新启动仍恢复完整原点。

该修正本地182项通过（5.305秒）、板端隔离182项通过（5.899秒）、正式182项通过（5.857秒），均0 failures、0 errors，物理Serial构造尝试0。含透明瓶底抖动回放、真实顶部/横向/深度/宽度/底座移动拒绝、身份/断帧重置、保持当前观察无重复恢复及错误姿态零运动。重新只读三组确认约[1489,1915～1916,1968,620,1500,1112]后，在同一本轮未执行的单次抓取范围内从当前观察继续，未重复恢复。

实际新观测约23.7 cm，000=1489，28个观测帧、24帧有效深度后，锁定5.25 cm并记录一次BLIND_GRASP_LATCHED。完成10个步骤：折回检索、最近变形、5段接近、1700闭爪、2段回撤，60个单轴运动帧。锁定后未再读取图像/深度，continued_identity_frames=0；闭爪实际005=1645，在原1620～1710范围内。第二段回撤003目标2235，3秒原只读到位确认曾连续两次读2215而通过；下一步发送前的新六轴读2214，超出原±20门槛，立即停止，未发送第三段回撤，不重发、不续行、不松爪、不恢复、不PDST。

停止后3组新鲜PRAD为[1489,748,2190,2216,1500,1638]、[1489,749,2190,2217,1500,1638]、[1489,749,2190,2217,1500,1638]。保持闭爪目标1700，不用目标冒充回读；实际是否夹住及滑落等待现场确认。虽然之后003又回门内，按失败即停约定本次动作授权结束，不自动继续。完整抓回未完成，不能宣称新视觉流程实机成功。

已仅离线预演剩余5步：3段原RETRACT各1000 ms（[1489,780,2260,2290,1500,1700]→[1489,790,2330,2345,1500,1700]→[1489,800,2400,2400,1500,1700]），再5000 ms折回[1489,2299,2450,910,1500,1700]，最后仅000回1500。全部保持1700、不开爪、不重新接近，mock通过、物理串口尝试0；保存remaining-return-preview.json。真实续回需新六轴、当前夹物/路径现场确认及新的仅回程授权，不直接重跑完整execute。

盲抓部署证据目录：D:\Agent\restore-backups\depth-preset-latched-20261025\与板端同名restore_backups目录；初始静止修正及实际抓取目录：D:\Agent\restore-backups\depth-preset-static-anchor-20261025\及/home/orangepi/restore_backups/depth-preset-static-anchor-20261025/。包含原代码zip、原SHA、逐文件备份、各轮测试、两次观察/单次抓取原日志、PRAD、诊断窗口与只读栈、剩余回程预演。23追踪冻结文件再次匹配，原手动源码/脚本/点位未改；相机及串口已释放。

## 100. 2026-10-25 用户确认已夹住；仅新盲抓持物回程003容差调为±25

用户明确现场确认“没有完全抓回但是已经抓住物体”，并提出物体可能与地面挤压、可以增加上下浮动。此处记录为实物夹持已确认、完整抓回未完成；不改写上轮运行summary中的软件状态。物体与桌面挤压仍是用户提出的待核实推测，不能仅凭PWM差异确定接触、载荷或碰撞原因。

按本轮软件调整要求，仅新深度分档持物回程的003由原±20调为±25 PWM，适用RETRACT、RETURN_CLOSED、BASE_RECENTER_CLOSED且005目标必须为1700。001/002仍±35、004精确1500、005仍原1620～1710闭爪回读范围，000回中仍精确1500；观察、开爪、接近、闭爪、原独立手动和旧NEAR入口不变。所有目标点位、关节限位、原实测单步120 PWM和原3秒只读到位确认均保留。此改动没有抬升、改路线、自动重试或续行。

此前失败点为003回读2214相对上一目标2235偏差21。新策略在回程发送前与到位后统一检查±25，避免一层接受、下一层又按旧20拒绝。公共execute_step仅增加可选策略回调，默认行为保持；新分档包装器只为持物回程启用。只有明确报告003位置偏差、成功完整写出命令、完整新鲜真实回读且所有关节均在各自范围内，才可转换到位结果；快照对象、实际PWM、原命令、写出标志和时间不改写，ENTRY_TOLERANCE_ACCEPTED记录原始原因、原始差异、实际值与新范围。写故障、缺回读、模拟冒充真实、过期及其他关节超差均不能被浮动策略掩盖；003±26仍停。

新增8项测试：25/26边界及其他轴边界、无效回读、真实21 PWM失败回放的发送前/到位后一致性、26停止不重试、写故障不提升、非回程和开爪不适用、120 PWM限制、5.25/1200及10.5/2400完整mock抓取/回撤/折回/回中连续±25偏差。连同旧回归共190项，本地通过（5.215秒），板端隔离190项通过（5.948秒），正式部署190项通过（5.979秒），均0 failures、0 errors，物理Serial构造尝试0。配置检查明确新入口held_return_wrist_tolerance_pwm=25、旧入口20。

原SHA与备份核对后逐文件部署6个文件：新分档模块、公共视觉执行辅助、独立入口配置/说明、对应新分档测试、专门说明及指令合集增量。23追踪冻结文件再次匹配，原手动源码/脚本/点位/测试/说明不变；记录追加前其余132个已归档文件哈希不变。工程外备份和证据为D:\Agent\restore-backups\depth-preset-return-tolerance-20261025\与/home/orangepi/restore_backups/depth-preset-return-tolerance-20261025/。

本轮只有软件修改、部署和隔离检查，没有打开真实串口/相机，没有发送恢复、回程、松爪、PDST或任何运动。仍是上轮持物中断后的状态，不以软件测试宣称完整抓回成功；不能从持物状态重跑默认execute自动开爪。真实剩余回程须新六轴与明确现场路径/夹物确认和单次授权。若现场存在挤压/拖擦，需先消除干涉并审核路径，不能用继续放大浮动强行拉回。

## 101. 2026-10-25 更正分档为23～24和26.8～28 cm

用户进一步更正：D435有效相机Z为23～24 cm时选择原手动5.25 cm点位，26.8～28 cm时选择10.5 cm点位，均包含两端；其他距离包括大于24且小于26.8 cm的间隔均不触发。旧20～30/30～35 cm分档已替换。规则标识更新为user_depth_presets_23_24_and_26p8_28_20261025_unverified，以区分历史运行；仍是用户指定候选，未经本轮实机完整抓回验证。

只修改新分档选择、入口配置/提示、对应边界及模拟测试、专门说明和指令合集增量。姿态、手动目标/路径、初始5000 ms恢复、静止15帧/1.5秒、确认后盲抓与持物回程003±25均保留。区间外会清空静止窗；新增区间采用原始合格相机Z判断，不对显示值舍入以扩大区间。

190项隔离测试：本地通过5.640秒，板端候选通过6.575秒，正式部署通过6.575秒，均0 failures、0 errors，物理Serial构造尝试0。覆盖两档所有端点、端点外相邻值、间隔/旧区间拒绝、四个边界反复跨越不累积静止帧，以及锁定后不再读相机的原回归。板端check_config已核对两个闭区间及回程容差25。

逐文件备份及哈希核验后部署6个文件，原追踪23个冻结文件与其余139个归档文件在记录追加前均未变化，原独立手动源码/入口/配置未修改。备份证据位于D:\Agent\restore-backups\depth-preset-narrow-bands-20261025\及/home/orangepi/restore_backups/depth-preset-narrow-bands-20261025/。本轮没有启动相机/串口、恢复、开爪、抓取或续回动作；不复用上轮已结束的运动授权。

## 102. 2026-10-25 新自动模式改用用户提供的持物回程中间姿态

用户提供原始positions为[1500,1386,2000,1200,1500,1653]，明确该中间姿态无干涉。新深度分档保持原观察、距离23～24→5.25与26.8～28→10.5、原接近及1700闭爪。闭爪后取消倒序RETRACT，保持锁定000，5000 ms变到[当前方向,1386,2000,1200,1500,1700]（RETURN_VIA_CLOSED），到位后折回[当前方向,2299,2450,910,1500,1700]，最后仅000回1500。1653记为用户提供的持物回读，符合原闭爪1620～1710，命令继续1700，不放松夹爪；用户提供的000=1500不替换锁定方向。

新点位均在原限位内，使用原宏变形执行方式，不把新回程拆成85 PWM停顿小段；原接近120 PWM实际步幅检查、完整新鲜PRAD、串口故障停止和持物003±25均保留。RETRACT容差兼容仅供历史诊断，新计划不生成该阶段。原独立手动与旧NEAR入口的原路线/点位不变。新中间姿态是用户示教点，不宣称已证明笛卡尔垂直上提或所有方向完整带物路径。

191项隔离回归全部通过：本地5.623秒、板端候选6.443秒、正式部署6.490秒，0 failures/errors，物理Serial构造尝试0。两档/四个方向验证原接近闭爪未改、闭爪后先到新中间点再检索回中、全程闭爪、无RETRACT；检查1653接受且命令1700、每一步失败立即停住、±25回程范围及旧入口回归。板端配置记录held_return_route=user_return_via_1386_2000_1200_20261025、held_return_via_base=latched_base_pwm、held_return_via_ms=5000。

逐文件备份部署6个文件，23追踪冻结与其余139个归档文件在记录追加前未变。证据目录D:\Agent\restore-backups\depth-preset-return-via-20261025\及/home/orangepi/restore_backups/depth-preset-return-via-20261025/，含完整模拟计划、候选/部署日志、原SHA及逐文件备份。本轮未启动真实相机/串口，未恢复、抓取、续回或松爪；用户对示教姿态的确认不记为本轮完整运动已执行或实机成功。

## 103. 2026-10-25 10.5档更正为26～26.8 cm，锁定后000左补偿2°一次

按用户更正，新自动模式有效相机Z为23～24 cm仍选5.25，26～26.8 cm改选10.5，两端均包含，其他距离拒绝。用户说明相机安装偏斜，因此初始对准/深度/静止锁通过后，第一步YAW_COMPENSATE_OPEN仅000向左补偿2°，不重新读相机或测距；补偿后的方向贯穿折回检索开爪、最近点、接近、闭爪及新中间回程，最终折回后才回1500。

已只读核对板端冻结标定：000正向left/CCW、8.148148 PWM/°，2°取整为+16 PWM（约1.964°），100 ms，仅发000。补偿前/后对000使用±2 PWM检查，防止原±20容差接受完全未转动；其他轴保留原范围。补偿失败立即停止，不重发、不抓取；补偿目标超出800～2400则在规划时拒绝，不截断2°。记录aim_base_pwm、补偿后base_pwm和真实PRAD，不用目标值冒充回读。原观察姿态、手动点位、新中间回程、持物003±25和旧入口均保持。

197项隔离测试通过：本地6.077秒、板端候选6.764秒、正式部署6.685秒，0 failures/errors，物理Serial构造尝试0。覆盖新档位端点/范围外、+16与冻结标定一致、2384/2385方向边界、补偿只动000且仅一次、跳过补偿或偏差3 PWM拒绝、补偿后停止不执行后续、后续沿补偿方向直到最后回中、锁定后不再读相机，以及旧回归。

部署6个增量文件，23追踪冻结及其余139个归档文件在记录追加前均未改变，独立手动源码/点位、默认配置及相机标定未修改。备份与证据目录D:\Agent\restore-backups\depth-preset-left-comp-20261025\及/home/orangepi/restore_backups/depth-preset-left-comp-20261025/。本轮无真实相机/串口启动和运动，不宣称2°补偿效果或完整带物回程已实机验证。

## 104. 2026-10-25 连续覆盖5.25～10.5 cm候选距离

用户要求两档之间的瓶子也可识别抓取。新模式保留相机23～24 cm对应5.25、26～26.8 cm对应10.5，在24～26 cm之间用d=5.25+(Z_cm-24)/2*5.25连续插值；相机23～26.8 cm以外仍拒绝。例如24.5→6.5625、25→7.875、25.5→9.1875 cm。grasp_plan接受5.25～10.5内有限小数，继续复用原独立手动PWM插值和分段接近；该源码/点位及原追踪均未修改。MAPPING更新为user_depth_continuous_24_to_26_20261025_unverified。

连续值随深度噪声改变，原先按档位数值变化清空静止窗会导致一直不能抓。因此删除新模式的离散数值重置，保留15帧/1.5秒及原4 mm深度、顶部/横向/宽度、底座、身份、新鲜度和范围外重置。静止通过后只用该窗真实3-D点的中位深度换算一次；交接身份守卫仍使用末帧真实点，避免透明瓶底的垂直中心抖动与中位点混淆。分别记录最新原始深度和camera_depth_for_distance_m。之后仍先仅000左补偿+16，再沿补偿方向盲抓、新中间姿态回程、折回检索和最终回中，不再读相机或刷新距离。

200项隔离回归通过：本地5.897秒、板端候选6.845秒、正式部署6.723秒，0 failures/errors，物理Serial构造尝试0。覆盖整个有效相机区间无空档/单调、两端固定区间、中间多距离/多方向手动计划复用、跨24/26边界的小噪声不会清空静止窗、末帧25.3 cm与静止中位25 cm不同仍锁定7.875、锁定后相机断开不重测、左补偿和持物容差及全部旧回归。

逐文件备份部署6个文件，23追踪冻结和其余139个归档文件在记录追加前均未变化。证据目录D:\Agent\restore-backups\depth-continuous-20261025\及/home/orangepi/restore_backups/depth-continuous-20261025/。本轮没有启动真实相机/串口或发运动。该连续规则和原手动中间点都属于插值候选，不能据此声称所有中间距离、瓶子外观或方向均已实机抓取成功；原bottle、置信度、完整框和深度质量门仍保留。启动命令不变。

## 105. 2026-10-25 用户确认额外前伸1 cm，执行最高10.5 cm

用户说明接近时夹爪会推远瓶子，要求每次多伸约1 cm；对上限询问明确回复“先加1 cm，最高保留10.5 cm上限”。实施执行距离=min(识别距离+1,10.5)，如5.25→6.25、7.875→8.875、9.5→10.5、10→10.5、10.5→10.5 cm。相机范围和连续识别映射保持原样，靠近上限时实际补偿不足1 cm，最远端不再前伸；不新增11.5 cm端点、不修改原限位或手动基线。

静止窗中位深度先生成识别距离，交接时仅计算一次执行距离，计划构造器只消费最终值，防止重复加1。窗口分别显示EST/EXEC，BLIND显示锁定执行距离；plan/events/summary记录estimated_distance_cm、最终distance_cm/latched_distance_cm、请求/实际补偿量、是否封顶和策略estimated_plus_1cm_capped_10p5_20261025。深度与原识别估计保持原值，不以补偿后的距离冒充测量。左补偿2°、盲抓、新中间姿态回程及各到位/故障检查不变。

202项隔离测试通过：本地6.092秒、板端候选6.852秒、正式部署6.744秒，0 failures/errors，物理Serial构造尝试0。含加1与9.5/10.5边界、无效或范围外输入拒绝、计划构造不再重复补偿、实际入口多深度闭爪目标核对、静止窗中位25 cm对应识别7.875/执行8.875、锁定后不重测和旧入口回归。板端配置extra_reach_cm=1、extra_reach_cap_cm=10.5、execution_grasp_range_cm=[6.25,10.5]。

逐文件备份部署6个文件，23追踪冻结及其余139个归档文件在记录追加前未变。证据目录D:\Agent\restore-backups\depth-extra-reach-20261025\及/home/orangepi/restore_backups/depth-extra-reach-20261025/。本轮没有启动真实相机/串口、恢复、抓取或松爪；额外1 cm是手动插值输入的补偿量，实际位移与成功率尚未由本轮实机验证。启动命令不变。

## 106. 2026-10-25 抓前左补偿由2°改为4°

按用户要求，YAW_COMPENSATION_LEFT_DEG改为4.0；沿用冻结8.148148 PWM/°及左转PWM增大，取整为+33 PWM（约4.05°），仍只在锁定后执行一次，仅发送000、100 ms、补偿前后±2 PWM和原120 PWM实际步幅检查保留。普通视觉朝向的20 PWM步幅不变。补偿目标超2400仍拒绝，允许锁定起点上界相应变为2367；不截断4°、不修改800～2400限位。后续保持补偿方向直到折回后回中，连续距离、额外前伸1 cm且最高10.5、闭爪1700及中间抓回点位不变。

202项隔离回归通过：本地6.697秒、板端候选6.769秒、正式部署6.843秒，0 failures/errors，物理Serial构造尝试0。覆盖+33计算、2367/2368边界、跳过/不到位补偿拒绝、仅动000且仅一次、后续方向1533/1233及完整抓回mock、额外前伸封顶和旧入口。逐文件备份部署6个文件，23追踪冻结和其余139个归档文件在记录追加前均未改变，历史真实回读记录不改写。证据目录D:\Agent\restore-backups\depth-left4-20261025\及/home/orangepi/restore_backups/depth-left4-20261025/。本轮无真实相机/串口启动或运动，不宣称4°补偿效果已实机验证；启动命令不变。

## 107. 2026-10-25 新自动入口默认2倍运动指令速度

用户要求机械臂至少快两倍。仅新depth_preset模式使用MOTION_SPEED_FACTOR=2：初始恢复、默认变形、闭爪、中间回程原5000→2500 ms；接近段原1000/600→500/300 ms；朝向和4°补偿100→50 ms；最终回中各段时长同步减半。点位、命令轴、实际步幅、限位、容差、距离连续映射、额外前伸1 cm且最高10.5、新中间回程路线不变。CLI transform_ms仍接受3000/5000基准，新模式实际1500/2500；旧NEAR、独立手动和原持续追踪保持旧时序。

新SpeedArmAdapter继承原手动执行器，先保留旧每轴短时长计算，再将真实帧T值减半，例如肩肘宏变形中的T0660变为T0330；不是只把阶段等待改短。协议最短20 ms保留，原本20 ms的微小动作无法再减半。原每帧40 ms间隔、动作后稳定等待、PRAD完整/到位和3秒只读确认、15帧/1.5秒静止锁均保留。因此2倍指令速度不等于完整周期实测耗时已减半，也不证明负载下实际运动速度或抓取成功率。

204项隔离回归通过：本地5.893秒、板端候选6.813秒、正式部署6.684秒，0 failures/errors，物理Serial构造尝试0。新增直接比较原/新串口T帧（宏变形、接近、小幅关节、4°和20 ms下限、奇数时长），以及内存假串口验证6个运动帧、T0330、阶段等待2.7秒=2.5+原0.2稳定等待、五个0.04秒帧间隔及仍读取到位。旧测试覆盖新起点恢复2500 ms、全流程及失败停止。

逐文件备份部署6个文件，23追踪冻结和其余139个归档文件在记录追加前均未变化，原手动基线无改动。备份证据D:\Agent\restore-backups\depth-speed2-20261025\及/home/orangepi/restore_backups/depth-speed2-20261025/。本轮没有打开真实相机/串口或发送运动；未以软件测试声称实机提速达标。启动指令不变。

## 108. 2026-10-25 额外前伸由1 cm改为0.5 cm

按用户要求，EXTRA_REACH_CM改为0.5，执行距离=min(识别距离+0.5,10.5)。例如5.25→5.75、7.875→8.375、9.5→10、10→10.5、10.25/10.5→10.5 cm；封顶开始点由9.5变为10 cm，仍只补偿一次。识别映射和相机范围不变，执行范围为5.75～10.5 cm；策略更新为estimated_plus_0p5cm_capped_10p5_20261025。窗口/确认提示/配置/记录和说明同步更新，显示值来自同一补偿常量。左补偿4°、2倍指令速度、中间回程、原限位及所有回读保护保持。

204项隔离回归通过：本地6.394秒、板端候选6.865秒、正式部署6.842秒，0 failures/errors，物理Serial构造尝试0。核对0.5补偿与10/10.25/10.5边界、无效输入拒绝、不重复加补偿、相机中位25 cm对应识别7.875/执行8.375和真实闭爪目标、速度帧和旧回归。逐文件备份部署6个文件，23追踪冻结及其余139个归档文件在记录追加前均未改变，原手动基线无改动。证据D:\Agent\restore-backups\depth-extra-half-20261025\及/home/orangepi/restore_backups/depth-extra-half-20261025/。本轮无真实相机/串口启动和运动；补偿效果尚待实机验证，启动指令不变。

## 109. 2026-10-25 仅最后额外前伸段改为当前半速

按用户要求，识别距离后的额外补偿（最多0.5 cm、仍封顶10.5）单独减速。真实入口将锁定识别距离额外传给计划构造器，在原接近路径中插入该识别距离对应的准确PWM边界，再生成EXTRA_REACH_SLOW到最终执行距离；此前完整普通接近点位/时长保留，不把整个最后旧分段误当作额外0.5。没有额外距离或PWM量化后没有额外运动时不插入慢段，靠近上限只减速实际剩余补偿距离。

ExtraReachStep保存同段普通时长，阶段等待乘2。SpeedArmAdapter仅在该阶段将同点位普通接近的每轴实际T时长乘2，当前速度减半；每步finally清空慢速上下文，防止影响后续1700闭爪、中间抓回和回中。普通动作仍用2倍指令速度，左补偿4°、盲抓、目标点位、原限位、实际120 PWM门槛和回读/故障停止均保留；慢段失败停在闭爪前，不自动重试、闭爪或续回。新增配置extra_reach_speed_relative_to_current=0.5、extra_reach_slow_stage=EXTRA_REACH_SLOW。

208项隔离回归通过：本地6.240秒、板端候选6.821秒、正式部署6.791秒，0 failures/errors，物理Serial构造尝试0。新增4项检查：多距离/方向识别边界和慢段范围、零补偿不加段、目标不一致拒绝；实际串口T时间与同段普通帧严格2倍且后续闭爪恢复原时长；慢段故障停止并清空上下文。实际入口mock核对慢段从识别PWM开始、次数及封顶跳过。原追踪23冻结和其余139个归档文件在记录追加前未变化，原手动基线未改。

逐文件备份部署6个文件；证据D:\Agent\restore-backups\depth-extra-slow-20261025\及/home/orangepi/restore_backups/depth-extra-slow-20261025/，含新计划预览和测试原始日志。本轮无真实相机/串口启动或运动，末端实际厘米速度/夹持效果尚待实机验证，启动指令不变。
