# 机械臂外部 USB 相机观察

在 Windows 电脑上使用 `USB2.0 PC CAMERA`，只观察机械臂，不控制机械臂。设备选择同时核对名称与 VID/PID `1908:2310`，直接绑定枚举所得的 DirectShow moniker；不会退回内置摄像头，也不使用固定 OpenCV 索引。

在仓库根目录的 Windows PowerShell 启动持续预览：

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File .\OrangePi\tools\usb-arm-observer\preview.ps1
```

Q/Esc 或关闭图像窗口退出，S 保存现场样张。默认显示可缩放的 960×520 OpenCV 窗口；原图尺寸由设备实际协商。退出后释放相机。窗口关闭只停止图像采集，不是机械臂停止按钮。

限定 31 秒复核采集：

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File .\OrangePi\tools\usb-arm-observer\preview.ps1 -Seconds 31
```

输出默认保存至 `archive\local\usb-observer\usb-arm-view-时间戳`。`usb_camera_sample.jpg` 是第一张真实帧，`latest.jpg` 每两秒刷新，`last.jpg` 是退出时画面；不会逐帧存图。`device.json` 保存设备选择和格式信息，`summary.json` 保存有效帧数、实际尺寸及以帧到达时间计算的平均帧率，`frame_times.json` 保存帧到达时间。预览与保存消费同一个真实采集源。缺少设备、同名设备歧义或连续三秒没有新帧时明确报错，不使用缓存画面报告成功。

已验证环境：Python 3.12、numpy 2.3.5、opencv-python 5.0.0.93、pygrabber 0.2、comtypes 1.4.17。依赖位于工作区的 `archive/local/usb-observer/usb-camera-runtime-20261011/deps`，没有修改香橙派依赖。Python 默认使用 PATH 中的 python，可用 `-Python` 指定其他 Python，用 `-Runtime` 指定依赖目录。

需要重建本地采集依赖时，在自己的 Windows Python 中执行：

```powershell
python -m pip install --target archive\local\usb-observer\usb-camera-runtime-20261011\deps numpy==2.3.5 opencv-python==5.0.0.93 pygrabber==0.2 comtypes==1.4.17
```

2026-10-11 验证记录：640×480，925 个有效帧，帧时间跨度 31.000 秒，约 29.806 FPS；预览实际显示同一源。驱动枚举提供 YUY2 的 640×480、352×288、320×240、176×144、160×120；库返回的 min/max 帧率标签存在倒置，原始信息保留，不据其宣称每种格式均已实测。软件未镜像，已纠正 DirectShow DIB 行方向；未验证驱动是否另有镜像设置。样张可以看到机械臂在画面左侧直立，部分基座位于下边缘，适合定性观察，不提供标定后的三维位置或碰撞路径证明。

本入口是抓取调试的外部观察工具，不替代完整 PRAD 检查，也不替代原 RealSense/YOLO 图像链。当前没有向香橙派发布网络视频流。原追踪文件保持不变。

DirectShow 采集实现复用 [pygrabber 源码](https://github.com/bunkahle/pygrabber)，显示使用 [OpenCV](https://docs.opencv.org/4.x/d8/dfe/classcv_1_1VideoCapture.html)。
