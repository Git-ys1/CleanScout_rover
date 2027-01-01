# 给 V 线：LAN-03 P3 管理员导航｜现在即可开工

> 2027-01-01 更新：下文是配对前的历史交接。现已在网页分别执行去 A、去 B，见 [C-6.0.8 验收和范围](C-6.0.8_网页导航控制.md)。已配对的设备无需重复配对。

## 直接给 V 线的执行指令

在 CleanScout_rover 根目录运行 `node OrangePi/catkin_ws/src/csrpi_edge_relay/test/control_peer.mjs python`。仅依赖 Node、Python 标准库。读同目录 control_peer.mjs 复用签名及示例，control_peer.py 是离线假车，固定公开向量只可用于测试。先跑通租约、A/B、取消、查询和回执，再做箭头和断线。回交 **配对入口、启动命令、已测清单、未测缺口**。不要改 OrangePi，不要自动发车，不要等下一版 C 发布。

板端已安装文件但未重启/配对。配对在香橙派本机终端运行 `python3 ~/cleanscout_rover/tools/pair_edge.py`。依次输入设备 ID、PC 私网 IPv4、设备凭据（24～1024 字符）、独立控制密钥。已有配置不会被覆盖。V 端凭据由管理员在受保护的部署端生成，不通过聊天、网页 JS 或 Git 传递。只读先验收时可以提前配齐，使用 `rover --readonly`。不配控制密钥时只能看。

## 实现约定

先做 P1–P3，暂不等 Agent。只改 vue3：edgeRelayHub.js 协商、navigation/live.js 设备状态、Express 管理员 API、pages/navigation/index.vue 按钮和工具。C 线负责 OrangePi；不要从浏览器直接 publish，不要使用旧 manual_control。正式配对前用假设备。原任务书的账号、设备授权和断线要求继续有效。

1. 保留 3015 /edge/ros 与 hello 的 navigation_readonly_v1。板端有独立控制密钥、lan_auto 且 guard 可用才追加 navigation_control_v1。后端仍回 hello_ack 的 accepted:true, deviceId,streamId,navVersion:1,navMode:"readonly"；双方支持且设备已配对时额外回 controlVersion:1,controlMode:"leased"。旧 ack 只能看。nav_catalog.control.enabled 仅协商成功才允许 true；目录 commandCatalog.commands 的 available 决定按钮。
2. V 负责稳定 deviceId、鉴权、凭据发放/轮换。板端 ~/.config/cleanscout/edge.json 只放 deviceId、url（ws://电脑私网IPv4:3015/edge/ros），edge.token 只用于既有 hello。新增 edge.control：独立随机 32 字节的 64 位小写 hex 文本，两个秘密文件 0600，绝不通过 hello、浏览器或 Git 分发。仅可信隔离局域网，签名不加密数据。
3. 控制双向统一外层 {"op":"control_signed","seq":1,"payload":"原始 JSON 字符串","mac":"hex"}。每个方向各自从 1 连续递增，每次重连重置。Node 用 createHmac('sha256',Buffer.from(keyHex,'hex')).update([direction,deviceId,streamId,String(seq),payload].join('\n'),'utf8').digest('hex')；direction 下行为 pc，上行为 edge。验签原文后再 JSON.parse，不重排字段，恒定时间比较；控制帧总长 ≤4096 字符。控制帧不得直通浏览器。每条内层含 controlVersion:1、deviceId、streamId。
4. V 每次依据实时 role/isEnabled/authVersion 和设备授权决定是否发包，actor.userId 用服务端生成的字符串。先下发内层 control_lease，附 action:"renew",leaseId,actor:{userId}，2 s 一次，6 s 失效；退出/撤销发 action:"revoke"。等 control_lease_ack（leaseId、accepted、code）成功再发目标。每设备单持有人。断线后新 stream 禁补发任务，只能查原 requestId。
5. 请求按 LAN-03 §6 原 JSON 作为 payload。先 navigation.go_to_point（name A/B、mapId）、navigation.cancel 和 navigation.get_request（targetRequestId），再接 send_goal / set_initial_pose（mapId,frameId:"map",x,y,yaw 弧度，协方差见目录）。请求和租约 ID 由 V 生成。get_request 返回被查任务的 control_result；按 requestId 和内部 seq 去重，勿与签名序号混用。accepted 不表示运动，running 有实际 goalId；任务终态与 stopped 分开显示，unknown 不得自动重试。roundtrip 先按 unavailable 禁用；不开放 mark、locate、detour、stop，pose/points 从目录取。ROS 初始位姿对应绿箭头，目标为 RViz 2D Nav Goal。
6. V 交回：普通账号/降权拒绝、双管理员竞争、旧协议拒写、重新登录不补发、过期/重复包、取消与停稳分别展示的测试结果，以及配对入口和启动命令；不要贴密钥。C/V 先假设备联调，再实机只读、静止握手，最后由主人安排运动窗口。

## C 线验证与限制

- 文件：tools/rover.sh、tools/pair_edge.py、run_rover.sh、cleanscout_rover.launch、drive_guard.py，csrpi_edge_relay/scripts/{lan_readonly,nav_control,nav_contract,ros_control}.py。目录通过 `rosrun csrpi_edge_relay lan_readonly.py --catalog` 离线导出；在线以本代 nav_catalog 为准。源代码已安装到板端，旧文件备份 ~/cv03.hfL4a7bW/before/。未替换正在运行的进程。没有 V 端配置时等待；旧服务器降级只读。取消任务不是 rover stop；后者退出整个导航 scope，独立 Agent 不受影响。
- 已测（退出码 0）：Windows 工作区 16 项、Edge 29 项、resident.mjs 旧版 Express 只读掉线重连、Node/Python 签名夹具；Noetic 隔离目录 base/test 36 项（含 6 项远程 guard 测试）、test/noetic_control.py 真消息模拟、启动模式展开 true/false/false、临时目录配对和权限。未测实车远程运动、网页权限或真机断网刹停。
- 指令序号按单任务递增；租约和签名使用本代独立计数。控制指令 ID 跨连接保持唯一。台账 ~/.ros/cleanscout/edge-设备ID.sqlite 持久保留，不自动清理，不随重连重放。未终结请求在重建连接时转 unknown，须先通过本地检查和查询核对，不允许 V 自动重试。管理员仅可取消自己的当前任务。guard 独立检查约 0.8 秒的本机保活，另有 6 秒远程租约。停稳需新鲜轮速、PWM、限速指令和状态；unknown 不证明停车。初始位姿为一次性发布，不能通过取消回滚，必须回看贴图。首版未开放远程 roundtrip；不要在网页拼自动循环。
