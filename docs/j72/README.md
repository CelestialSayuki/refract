# iPad Air（J72）

设备 `j72`：J72AP / iPad4,2（A1475），A7（S5L8960X）。原机系统 iOS 12.5.8（16H88）。

**状态：iPadOS 13.7、14.8、15.8.8、16.7.16、17.7.12 已上机验证。** 详见 [13.md](13.md)、[14.md](14.md)、[15.md](15.md)、[16.md](16.md)、[17.md](17.md)。

`ipsw/` 里需要：

```text
ipsw/iPad_64bit_12.5.8_16H88_Restore.ipsw          # J72 原机
ipsw/iPad_64bit_TouchID_13.7_17H35_Restore.ipsw    # J96，同时提供 J97 的设备树；装 13 时用
ipsw/iPad_64bit_TouchID_15.8.8_19H422_Restore.ipsw         # 装 15 时用
```

14、15 只用 13.7 的内核搬驱动，没有整包会自动单独下载那一个文件。

15 的内核、设备树改动见 [15-17.md](15-17.md)。16 的见 [16.md](16.md)，17 的见 [17.md](17.md)。

J71（Wi-Fi 版，见 [docs/j71](../j71/README.md)）、J73 和它同一份 IPSW、同一个内核，只差设备树和机型文件；J73 还没有适配。
