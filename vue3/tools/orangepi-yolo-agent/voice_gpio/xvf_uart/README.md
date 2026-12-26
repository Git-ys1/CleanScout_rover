# XVF3800 串口收音

使用现有的 ReSpeaker `X1D22 → 香橙派 5 Max 物理 Pin 19`。ReSpeaker 用这根线向香橙派 UART4 单向发送音频，串口参数为 460800、8N1，音频格式为 16 kHz 单声道 S16_LE。香橙派调用现有的本地中文识别服务。[XMOS 引脚定义](https://www.xmos.com/documentation/XM-014888-PC/pdf/xvf3800_datasheet_v3.2.1.pdf#page=18) · [RK3588 引脚复用](https://kernel.googlesource.com/pub/scm/linux/kernel/git/mmind/linux-rockchip/+/for-next/arch/arm64/boot/dts/rockchip/rk3588-base-pinctrl.dtsi)

- `firmware/` 使用 XMOS 的 `lib_mic_array` 7.2.0、`lib_sw_pll` 2.5.0 和 `lib_uart` 3.2.0。固件对四颗板载麦克风取样，按四路平均值输出单声道 PCM。[麦克风库](https://github.com/xmos/lib_mic_array/tree/v7.2.0) · [时钟库](https://github.com/xmos/lib_sw_pll/tree/v2.5.0) · [串口库](https://github.com/xmos/lib_uart/tree/v3.2.0)
- `xvf_pcm_frame.c` 将 160 个样本封装成一个 332 字节帧，包含 `XPCM` 同步标记、32 位小端序号、PCM 负载和 IEEE CRC-32。每帧传输约 7.2 毫秒。
- `rk3588-xvf3800-uart-rx.dts` 将物理 Pin 19 配为 UART4 接收，释放试验用 SPI0 引脚。
- `capture.py` 校验 CRC 和帧序号，收齐一段连续 PCM 后调用现有 ASR。Agent 支持配置 `"capture_source": "xvf3800_uart"`、`"capture_device": "/dev/ttyS4"` 和 `"capture_gain": 48`。Agent 对串口输入做有符号 16 位饱和增益，再沿用语音活动检测、对话和播报。串口掉帧时重新收集语句。

## 构建和验收

固件按 XMOS 参考布线使用板内的 `X1D11 → X0D35` 时钟回路，依次产生 24.576 MHz 主时钟和 3.072 MHz PDM 时钟。首次实测需要确认圆板上的时钟和四路样本都有信号。这个版本提供四麦混音和单向录音，板载降噪、波束成形、I²C 控制和扬声器播放需要额外的固件实现。[XVF3800 芯片资料](https://www.xmos.com/documentation/XM-014888-PC/pdf/xvf3800_datasheet_v3.2.1.pdf#page=18)

在 XTC Tools 15.3.1 命令行环境下，从本目录配置并构建固件。源码依赖下载到 `build/deps`。[XMOS XTC Tools 安装说明](https://www.xmos.com/documentation/XM-014363-PC/html/installation/install-configure/install-tools/install_xtc.html)

```text
cmake -S firmware -B build -G "Unix Makefiles"
xmake -C build
```

香橙派也可以用 `toolchain/` 里的 XTC Tools 15.3.1。它来自 XMOS 官方 Linux x64 构建镜像，用 QEMU 在香橙派上运行。[XMOS 构建镜像](https://github.com/orgs/xmos/packages/container/package/xcore_builder)

```bash
cd ~/Agent/voice_gpio/xvf_uart
source toolchain/activate.sh
xcc --version
cmake -S firmware -B toolchain/build-release -G "Unix Makefiles" -DXMOS_SANDBOX_DIR="$PWD/toolchain/release-deps"
cmake --build toolchain/build-release --parallel 4
```

生成的 `firmware/bin/xvf3800_uart_capture.xe` 已通过两个 tile 的资源检查。升级包位于 `toolchain/image-check/xvf3800_uart_capture.unmute.upgrade.bin`。`xflash --analyze` 校验通过，确认板厂官方镜像和该升级包使用相同的 15.2 引导格式。外置 Flash 参数采用 XVF3800 参考配置，用于生成升级包。[XMOS DFU 说明](https://www.xmos.com/documentation/XM-014888-PC/html/modules/fwk_xvf/doc/user_guide/07_dfu_operations.html)

修订版在采集前将 ReSpeaker 的 `X0D30` 麦克风静音管脚拉低。已用现有接线现场验证，香橙派从 `/dev/ttyS4` 接收实录并识别「你好，你是谁」，Agent 生成中文回复，本机 FreeBuds 6i 播放成功。验收使用约 5 厘米的讲话距离和软件增益。车载扬声器回放仍需单独实现。[Seeed 板级 GPIO 定义](https://wiki.seeedstudio.com/respeaker_xvf3800_introduction/#gpio)

`toolchain/image-check/xvf3800_uart_capture.status.upgrade.bin` 增加约 250 毫秒的红灯启动提示。它共用麦克风静音控制脚，在时钟就绪后、麦克风开始采样前闪一次。刷写后现场确认红灯短闪，串口在 2 秒内收到 200 个连续且校验正确的音频帧。原厂安全模式仍以红灯持续闪烁为标志。[Seeed 安全模式](https://wiki.seeedstudio.com/respeaker_xvf3800_introduction/#safe-mode)

刷写前保留 `../vendor/respeaker_xvf3800_i2s_master_v1.0.9_48k.bin` 作为回滚镜像。首次上板时需要有人可以按住 BUT_A 上电进入原厂安全模式，通过现有 I²C 线回滚。[Seeed 安全模式](https://wiki.seeedstudio.com/respeaker_xvf3800_introduction/#safe-mode)

在已安装识别模型的香橙派上，使用模型自带的样本和虚拟串口执行静默自检。

```bash
cd ~/Agent
.venv/bin/python -B voice_gpio/xvf_uart/self_test.py voice_runtime.py
```

## 扬声器回放固件

构建时加上 `-DXVF_ENABLE_PLAYBACK=ON`，并使用 XMOS `lib_i2c` 6.4.0 和 `lib_i2s` 6.0.0。这个固件保留 UART 收音和红灯开机提示，在原有 I²C4 线上新增 `0x2D` 音频从机。香橙派发送 16 kHz 单声道 IMA ADPCM，ReSpeaker 解码后通过板内 I²S 向 TLV320AIC3104 送音频。功放在待机和中止时关闭。

初次验收需要确认上电红灯短闪、UART 收音连续、`0x2D` 能读到回放状态，并从已接回的扬声器听到低音量测试句。回滚可通过工厂安全模式重新写入已验证的 `xvf3800_uart_capture.status.upgrade.bin`。 [Seeed 安全模式和扬声器](https://wiki.seeedstudio.com/respeaker_xvf3800_introduction/#safe-mode)
