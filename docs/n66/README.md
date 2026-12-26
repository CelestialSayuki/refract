# iPhone 6s Plus（N66AP）

设备 `n66` 对应 N66AP / iPhone8,2，A9（S8000，芯片编号 0x8000）。原机系统为 iOS 15.8.8（19H422）。N66mAP 与 N66AP 共用 IPSW，但不在本目标的支持范围内。

## iOS 16.7.16

目标 `n66-ios16` 使用 J71sAP 内核和 D21AP 根文件系统。主电源管理保留 J71sAP 的 iOS 16 驱动，按 N66AP 的 D2255 硬件适配。设备树、充电和触控配置来自 N66AP，显示供电和面板驱动来自 D21AP。组件清单和验证范围见 [16.md](16.md)。

将原始固件放入仓库的 `ipsw/` 目录。

```text
ipsw/iPhone_5.5_15.8.8_19H422_Restore.ipsw
ipsw/iPad_64bit_TouchID_ASTC_16.7.16_20H392_Restore.ipsw
ipsw/iPhone_5.5_P3_16.7.16_20H392_Restore.ipsw
```

使用 Refract 原有入口查看补丁。此命令不连接设备。

```sh
.venv/bin/python refract.py --device n66 list --target n66-ios16
```

目前已完成目标注册和基础驱动的离线移植。**完整启动链尚未跑通。** 即使系统被识别为已安装，也不能据此判断能否启动。分区操作可能清空所选卷。遇到 `extract-im4m` 查询失败时，请保留现有卷，参见[验证范围](16.md#验证范围)。
