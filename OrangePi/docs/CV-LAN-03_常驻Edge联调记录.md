# CV-LAN-03 常驻 Edge 联调记录（C-6.0.6 / V-3.0.2 发布后工作区）

更新：以下是 P1/P2 阶段历史记录。P3 已完成配对并通过网页 A、B 两次单目标实测。见 [C-6.0.8 验收和范围](C-6.0.8_网页导航控制.md) 和 [V 线原开工单](CV-LAN-03_P3_V线开工单.md)。

2026-12-31。已发布的 tag 不含本文改动。板端只在独立目录测试，未替换现场 rover。

- P1：scripts/nav_contract.py 提供 8 个 navigation 命令的目录、前提、权限、参数和结果格式。lan_readonly.py --catalog 可离线读取。目录声明不等于有执行权限。
- P2：工作区 rover 随导航拉起独立 Edge；rover --readonly 或 rover lan 只读，rover --no-edge 关闭。连接失败不阻塞导航。设备自有 ~/.config/cleanscout/edge.json（deviceId、url）和 edge.token（0600），不要提交。配置缺失 3 秒再查，鉴权失败 60 秒，网络退避约 1、2、5、10、30 秒；5 秒 ping，15 秒无响应重连。重连换 streamId，重订阅并重发快照，不续跑旧任务。
- P3：test/control_fixture.py 只模拟租约、幂等和状态，未连接底盘。V 端目前只读握手；管理员签发、租约与本地抢占、取消后停稳确认、真车断网测试未验收。禁止根据目录直接开启写权限。P4/5 由 V 端对接。

## 复现与结果

在 OrangePi/catkin_ws 运行 python -m unittest discover -s tests（16 项）和 python -m unittest discover -s src/csrpi_edge_relay/test（22 项）。从仓库根运行 node OrangePi/catkin_ws/src/csrpi_edge_relay/test/resident.mjs <Python路径>，临时后端强制掉线，两次连接均得到新会话、快照、TF、有效 A/B，未获运动权限。

香橙派 test/bag_stream.py 按 2 倍速读取 round1.bag，配 407 静态图与首条静态 TF，向电脑临时 V 后端发送只读数据。135 帧扫描，接收瞬间 TF 就绪 133 帧（不是全部就绪）；500 条 TF、114 条局部轨迹、两个独立成功结果、两个有效点位、6,910,462 字节。未通过 ROS 回放控制指令，不能当作网页发车或新实车成绩。测试用临时设备与口令不复用。
