# iPad Air 2 Wi‑Fi + Cellular（J82）

设备 `j82`：J82AP / iPad5,4（A1567），A8X（T7001）。原机系统 iPadOS 15.8.8（19H422）。

**状态：macOS 12.6 是实验性移植。** 2026-12-28 在一台 64 GB 的 J82 上验证到首次设置助理、桌面、显示、基础触控/设置流程和 USB SSH；蜂窝基带未移植。详见 [macos12.md](macos12.md)。

实机卷表是 s1 System、s2 Data、s3 Baseband Data、s4 Hardware、s5 Preboot、s6 Update。基带数据卷永不分配、不格式化、不删除。实测把 macOS 装到空闲的 s7/s8，保留原机 iPadOS。

`ipsw/` 里的两份包与 [J81 的 macOS 12.6 移植](../j81/macos12.md) 相同；内核、iBSS/iBEC 和系统镜像也共用，只有 DeviceTree、SEP 固件和机型文件按 J82 区分。
