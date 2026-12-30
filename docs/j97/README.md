# iPad mini 4 Wi-Fi + Cellular（J97）

设备 `j97`：J97AP / iPad5,2，A8（T7000，2 核），2 GB 内存。原机系统 iPadOS 15.8.8（19H422）。

**状态：macOS 12.6 只做过离线构建，从来没有在实机上启动过。** 内核、iBSS/iBEC、系统镜像和 [J96](../j96/README.md) 相同，只有设备树和 SEP 固件不同，
做法见 [J96 的 macos12.md](../j96/macos12.md)；那里的上机结果只来自 J96。基带没有移植。

原机分区按 J82 写（s3 是基带数据卷，永不分配、不格式化），没有实机核对过，以 `slots identify` 读到的为准。
