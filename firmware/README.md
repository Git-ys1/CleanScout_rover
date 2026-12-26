# STM32 下位机 · C-6.0.0

现车默认维护 [cleanscout_combined_controller](cleanscout_combined_controller/README.md)。该工程同时处理底盘、机械臂和全局急停。调试前核对实板固件及串口，不要把旧单域程序作为默认烧录入口。

| 路径 | 内容 |
| --- | --- |
| [Keil 工程](cleanscout_combined_controller/CleanScout_Combined.uvprojx) | 合并固件源码、构建和烧录目标 |
| [tools](tools/) | RF1 串口探针，部分参数会触发实际运动 |
| [docs](docs/) | 历史执行层变更和迁移方案 |
| [接口](../docs/03_通信协议/DUAL_UART_PROTOCOL.md) | 双串口协议与状态 |
| [测试记录](../docs/05_测试与验收/VERIFY/combined_dual_uart_controller_verification.md) | 下位机交付时的测试边界 |
| [树莓派验收](../Raspberrypi/docs/树莓派ROS新下位机验收记录.md) | 后续 ROS 运动链验证 |
| [旧固件](../archive/STM32/) | 独立底盘、独立机械臂、商家基线与 F411 工程，用于离线追溯 |
