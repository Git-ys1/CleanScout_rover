# CleanScout_rover · C-6.0.4

实验室清扫巡检机器人。香橙派单机 ROS Noetic 在行驶中用激光修正定位，无需树莓派、Ubuntu PC 或云端令牌。[日常指令](Raspberrypi/指令合集.txt)默认实车、不自动发车、禁倒车。全周雷达下可单独开启受保护倒车试验。[发布说明](Raspberrypi/releases/C-6.0.4/RELEASE.md) · [实车与录包对照](Raspberrypi/docs/C-6.0.4_单板导航与后向观测.md)

## 开发入口

| 位置 | 维护范围 | 首先阅读 |
| --- | --- | --- |
| [Raspberrypi](Raspberrypi/) | 香橙派单机 ROS Noetic 工作区源码，保留原目录名 | [实车部署](Raspberrypi/catkin_ws/README.md) · [只读验收](Raspberrypi/catkin_ws/C-6.0.2.md) |
| [OrangePi](OrangePi/) | RK3588、RKNN YOLO11、D435、机械臂 | [现场交接](docs/04_部署与操作/OrangePi_RK3588_机械臂视觉抓取交接书.md) · [动态抓取](OrangePi/rk3588_ai/arm_grasp_pipeline/README.md) |
| [firmware](firmware/) | STM32F103RCT6，USART2 接底盘主机，USART3 接香橙派，UART5 接舵机 | [合并固件](firmware/cleanscout_combined_controller/README.md) · [协议](docs/03_通信协议/DUAL_UART_PROTOCOL.md) |
| [vue3](vue3/) | uni-app、Express、Prisma、部署与管理平台 | [开发说明](vue3/README.md) |
| [docs](docs/) | 共享资料、协议、部署、验收与版本记录 | [目录索引](docs/README.md) |
| [archive](archive/) | 历史工程、旧工具、回滚版本及本地资料 | [归档说明](archive/README.md) |

## 重启状态

- [版本记录](CHANGELOG.md) · [合并清单和复测](docs/06_版本记录/C-6.0.0_合并记录.md) · [合并前审阅](docs/06_版本记录/C-6.0.0_交接包审阅.md) · [路径迁移表](docs/06_版本记录/C-6.0.0_工作区迁移.md)
- [上版仓库说明](docs/01_项目总览/旧版仓库首页.md)保留旧版本入口和部署背景。旧的独立固件只作回滚参考。
- [香橙派指令合集](OrangePi/rk3588_ai/指令合集.md)含历史实机命令。先核对现场版本，分开验证 YOLO 与只读 PRAD。闭爪与重复抓取仍待实测，不能以串口写入或动作完成作为抓取成功依据。
- 新来件本机存放位置为 `archive/local/来件/`。审阅入口为 `archive/local/C6-review/index.html`。这些本机数据不进入 Git。

## 本地无硬件检查

在仓库根目录运行。先按[复测说明](docs/06_版本记录/C-6.0.0_合并记录.md)准备环境。VS Code 默认任务只检查合并固件资源，不会烧录。

```powershell
python -X utf8 -B -m pytest -p no:cacheprovider -q OrangePi/rk3588_ai/arm_grasp_pipeline OrangePi/rk3588_ai/arm_tracking_demo/tools/test_restore_safety.py
python -X utf8 -B -m pytest -p no:cacheprovider -q -o "python_files=test_*.py" vue3/tools/orangepi-yolo-agent
python -B -m unittest discover -s firmware/cleanscout_combined_controller/tests
& ./firmware/cleanscout_combined_controller/scripts/static_audit.ps1
```
