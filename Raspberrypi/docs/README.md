# CleanScout Raspberrypi 协作任务书

本目录保存由 Raspberrypi / ROS 维护侧提出、但需要其他子系统先完成的跨团队任务书。
任务书用于冻结接口和验收口径，不表示 Raspberrypi 维护者接管对应子系统源码。

## 单板导航实测

- [日常三条指令](../指令合集.txt) · [旧版只读及分布式命令归档](C-6.0.2_只读与历史指令.txt)
- [雷达视野与 Vue3 导航界面选型](雷达视野与Vue3导航界面选型.md)（研究建议，未改变运行栈）

- [C-6.0.3 香橙派单机导航实测与自动纠偏调研](C-6.0.3_单机导航实测与自动纠偏调研.md)：实车已跑通；控制和局部代价地图更新超时列为已知问题。

## 当前任务

| 文件 | 执行方 | 状态 | Raspberrypi 后续动作 |
| --- | --- | --- | --- |
| [`下位机双串口双协议合并任务书.md`](下位机双串口双协议合并任务书.md) | STM32 / 下位机维护方 | 合并固件已烧录，Raspberrypi 运动链已验收 | 机械臂与双域剩余门槛由对应维护方继续验收 |
| [`combined_dual_uart_controller_verification.md`](../../docs/05_测试与验收/VERIFY/combined_dual_uart_controller_verification.md) | STM32 / 下位机维护方 | ROS 实测前的原始交付记录 | 保留当时结论，由后续 Raspberrypi 验收记录补齐运动链结果 |
| [`树莓派ROS新下位机验收记录.md`](树莓派ROS新下位机验收记录.md) | Raspberrypi / ROS 维护方 | 通过 | 可继续接入 PC 导航和分布式 ROS 联调 |

## 边界

1. Raspberrypi 侧负责提出当前 RF1 串口兼容要求和 ROS-ready 验收条件。
2. 下位机维护方负责固件架构、编译、烧录、双 UART 并发和板级验证。
3. OrangePi 侧负责机械臂上位机协议适配；需要变更时必须保留 legacy 回退。
4. 任务书不得包含设备密钥、网络凭据或现场密码。
