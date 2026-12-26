# Orange Pi 5 Max 排针语音原型

这一阶段验证在 Linux 用户态执行 16 kHz 双声道 Philips I²S 的时间预算和样本位序。诊断只读 GPIO3 寄存器，线上的录音、播报和 I²S 同步仍待台架实测。

```bash
cd ~/Agent/voice_gpio
gcc -O3 -Wall -Wextra -Werror -std=gnu11 -o gpio_i2s gpio_i2s.c
./gpio_i2s self-test
sudo ./gpio_i2s probe
sudo ./gpio_i2s probe-fast
sudo python3 read_xvf_version.py
```

读版本脚本暂时用 GPIO1_A2 和 GPIO1_A3 以开漏方式访问 `0x2c`。ReSpeaker 进入工厂安全模式后添加 `--dfu`，读取 DFU 版本。退出时释放两根线。 [Seeed 控制协议](https://wiki.seeedstudio.com/respeaker_xvf_3800_i2c_list/#read-firmware-version-example) [Seeed DFU 命令表](https://github.com/respeaker/reSpeaker_XVF3800_USB_4MIC_ARRAY/blob/master/host_control/rpi_64bit/dfu_cmds.yaml)

`rk3588-xvf3800-spi-lab.dts` 为硬件 SPI 从机实验提供设备树输入。编译合并成功只证明设备树引用可以解析。ReSpeaker 端需要 48 kHz I²S 主机固件。通过台架测试确认双向槽位对齐、时钟中断处理和连续音频后才能启用车载语音。 [ReSpeaker 时钟角色](https://wiki.seeedstudio.com/respeaker_xvf3800_introduction/#i2s-firmware-and-home-assistant-integration)

`gpio_i2s spi-pack` 与 `gpio_i2s spi-unpack` 用于静音验证格式。它们在标准输入输出之间转换 16 kHz 单声道 S16_LE PCM 与 48 kHz 的 SPI 槽位字节。SPI 端每帧使用一个 32 位槽位，内存中用两个按传输顺序排列的 16 位小端字保存。需要先在真机核对槽位边界和字序，再把这些字节交由硬件收发。

已在香橙派上原生编译 XMOS I²C 更新器，路径为 `vendor/xvf-host-native/build/xvf_dfu`。它使用 `/dev/i2c-4`，并已通过共享库加载和 `--help` 测试。官方 48 kHz I²S 主机固件校验后暂存于 `vendor/`。只有 ReSpeaker 的工厂模式应答后，才可继续确认版本、备份并验证实际录放。 [XMOS 主机更新器](https://github.com/xmos/host_xvf_control) [Seeed Safe Mode](https://wiki.seeedstudio.com/respeaker_xvf3800_introduction/#safe-mode)

静音收音实验使用 40 针排针的物理 Pin 23（接 ReSpeaker `X1D10`）、Pin 24（接 `X1D01`）和 Pin 19（接 `X1D00`）。运行中的 48 kHz 主机固件报告构建名称 `inthost-lr48-sqr-i2c`。在 INT-Host 配置中，`X1D00` 是音频输出，`X1D22` 是参考音频输入。保留原有 I²C 和共地。两块板断电后接线，香橙派启用本目录的 SPI 从机覆盖层。 [XMOS XVF3800 引脚表](https://www.xmos.com/documentation/XM-014888-PC/pdf/xvf3800_datasheet_v3.2.1.pdf#page=16)

`gpio_i2s spi-clocks` 以只读方式核对两个时钟。`gpio_i2s header-clocks` 检查 40 针排针上的 28 个 GPIO 是否出现预期帧频。`gpio_i2s spi-capture 3` 在确认信号后从 `/dev/spidev0.0` 获取指定秒数的原始字节，数据交给 `spi-unpack` 后可对接本地 ASR。 [ReSpeaker 排针图](https://files.seeedstudio.com/wiki/respeaker_xvf3800_usb/pinout.jpg) [Orange Pi 5 Max 排针手册](https://orangepi.net/wp-content/uploads/2024/09/OrangePi_5_Max_RK3588_User-Manual_vv1.2-1.pdf#page=231)
