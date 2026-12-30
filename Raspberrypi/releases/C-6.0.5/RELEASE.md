## 一条命令启动，按名称前往已记录的位置

香橙派桌面输入 `rover`，默认 407 地图、一次自动初定位、随行 AMCL 与受保护倒车。不再需要倒车环境变量。要求 360° 雷达、线束固定、周围净空并有人看护。先复核贴图；启动匹配不足时用 2D Pose Estimate。不会自动发车。

- 停稳后在另一终端用 `rover mark A` 记录坐标和朝向，`rover points` 查看当前地图点位。
- `rover go A` 或 `rover go B` 单次前往，复用 RViz 的 /drive/goal 防护入口。转交不代表到达。
- `rover cancel` 取消目标、保留导航；`rover stop` 退出。NoMachine 卡住时可通过 SSH 执行，断画不代表停车。未确认停稳时现场断电。
- 倒车边界 0.50～0.55 m 仍立即停止倒车，给重规划留 2.3 秒。TEB 提前倾向宽路，`rover detour` 仅建议过渡点。未证明所有窄道都能自动绕行。

## 转弯为什么更贴图

18 段拟合、3 档速度、6 段留出验证。仅实车导航反馈侧 k_m 从 0.342587 降到 0.239 m，命令侧不变。同一组留出数据，里程计转角相对激光配准的平均绝对差 **6.206° → 0.166°，下降 97.3%**。右、左斜向实车均到达，运动贴图率平均 80.0%、76.1%；停车后仍有约 10° 航向过冲。不是外部真值或无人巡逻成功率。

[斜向右转](https://github.com/Git-ys1/CleanScout_rover/releases/download/C-6.0.5/C-6.0.5_right.gif) · [斜向左转](https://github.com/Git-ys1/CleanScout_rover/releases/download/C-6.0.5/C-6.0.5_left.gif) · [逐段 CSV](https://github.com/Git-ys1/CleanScout_rover/releases/download/C-6.0.5/C-6.0.5_km.csv) · [实验方法](https://github.com/Git-ys1/CleanScout_rover/blob/C-6.0.5/Raspberrypi/docs/C-6.0.5_转角标定与斜向验收.md) · [指令](https://github.com/Git-ys1/CleanScout_rover/blob/C-6.0.5/Raspberrypi/指令合集.txt)

动图为同包里程计重算，不叠加 AMCL。板端 bridge 26 项、本机 13 项测试通过。隔离 ROS 实测 A/B 点位读入、转发和取消，未接电机。C-6.0.6 验收实车往返和固定路线巡逻；C-6.0.7 联调本地前后端。
