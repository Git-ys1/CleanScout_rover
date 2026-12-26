# 非 ROS 瓶子抓取入口

入口：`tools/bottle_cartesian_grasp.py`，启动器：`scripts/run_bottle_cartesian_grasp.sh`。

参考本机 `D:\BaiduNetdiskDownload\01.树莓派源码\src\car_vision` 中的
`dynamic_space_grab.py`、`color_rect_pick_d.py`、`arm_ik_sdk.py` 和 `Kinematics.py`：
追踪稳定后测距，像素与深度反投影，通过当前末端姿态和相机安装关系得到基座目标，
求 IK 后到目标并闭爪。参考源码的俯仰搜索也用于可达性规划。

这里继续使用现有 RKNN YOLO11、对齐 D435、原持续追踪、完整六轴 PRAD、
本机运动学/手眼/TCP/限位及 NoMachine OpenCV 窗口。没有引入 ROS2，也没有复制
另一台机械臂的连杆长度、相机变换、半径补偿、舵机角度、70° 抓取或搬运点位。

## 执行顺序

1. 从当前打开的夹爪姿态开始，复用原追踪；不自动初始化。
   仅本入口定位时将单步限制为 20 PWM、俯仰增益不超过 0.3 PWM/px，
   减少近处高瓶在画面上下边缘之间的过冲；仍为 100 ms，死区 ±18 px。
   定位结束恢复本入口原配置，纯追踪和旧抓取的参数不改。
2. 重新获取同一瓶子的五帧稳定 RGB-D 目标和完整 PRAD。
   大窗口的深度还须与目标中心周围的小窗口一致，偏差超过 15 mm 或中心缺少
   合格样本时拒绝三维锁，避免把其他高度的近层按中心射线投影。
3. 发送任何预抓取动作前，检查完整预抓取、13 段接近及末尾插入。
4. 原 110 mm / 40° 预抓取之后，按原 8 mm 路径逐段接近。
   在 0～40° 内搜索非递增的可达俯仰角，每段请求角度最多改变 5°；
   优先保留原角度。使用 PWM 量化后的 FK 检查 5～10 mm 步长及 120 PWM 关节步幅。
   30 mm 以内保持请求角度 0°，原实际水平/高度核验仍有效。
5. 每段仍读取新 PRAD、新 RGB 身份，深度可信时核对目标，
   近场深度无效时仅使用原有有限距离的远处目标保留策略。瓶子必须静止。
6. 最后插入 6 mm，候选 2000 闭爪并保持。这个入口没有抬升阶段。

俯仰搜索只在运动前进行，缓存各候选的 FK；不增加逐帧搜索、日志或线程。
预检中的未来 PWM/FK 是规划预测，执行仍重新读取 PRAD，不拿规划值冒充实际姿态。
路径不可达、回读缺轴、深度不稳定、身份改变、到位超过 5 mm / 2° 均停止后续指令。
原纯追踪文件和全局配置不变；旧抓取入口只增加与新入口的进程互斥检查。

## 命令

不打开相机/串口的配置检查：

```bash
~/rk3588_ai/rknn_lite_env/bin/python3 ~/rk3588_ai/arm_grasp_pipeline/tools/bottle_cartesian_grasp.py --max_stage close --test_close_pwm 2000 --dry_run false --enable_arm --check_config
```

真实相机配合模拟串口，验证程序调用（模拟姿态不代表真实姿态）：

```bash
bash ~/rk3588_ai/scripts/run_bottle_cartesian_grasp.sh --max_stage close --test_close_pwm 2000 --dry_run true
```

完整六轴回读及新目标/完整路径核对通过，并取得本轮现场运动确认后，一次真实夹持：

```bash
bash ~/rk3588_ai/scripts/run_bottle_cartesian_grasp.sh --max_stage close --test_close_pwm 2000 --dry_run false --enable_arm
```

运行至完成或明确故障，不自动重试；Q/Esc/Ctrl+C 阻止后续指令，已发送的一步可能继续完成。
退出保持姿态，无自动 PDST。闭爪回读成功记为 `close_command_confirmed_grasp_unverified`，
实际是否夹住须现场确认。2000 仍为候选，不写成已标定。

2026-10-05 晚间已取得完整 PRAD并完成一次小步定位；210 项 mock 通过。
实机中心深度与大窗口近层仍不一致，暂未通过新的测距检查；实际完整夹持尚未成功。
可在透明瓶身中间朝向相机处贴哑光纸条，再重新只读核对；不以旧距离代替测量。
本轮状态及单次授权结果以 `RESTORE_REPORT.md` 第 44～45 节为准。
