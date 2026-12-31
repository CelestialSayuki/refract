# iPad mini 2 蜂窝版（J86）

[Install and boot macOS Monterey on J86 (English)](macos12.en.md)

设备 `j86` 对应 A1490（iPad4,5、J86AP、A7），原机系统为 iOS 12.5.8（16H88）。
目前只有 [macOS 12.6（21G115）](macos12.md) 的实验性配置。按本指南安装会覆盖原机 iOS。每次关机或重启后都需用 Mac 和 USB-A 转 Lightning 数据线引导。

## 实机验证

在一台 64 GB 的 J86 上完成了首次设置并进入桌面。终端可以运行，Wi-Fi 能连接并访问互联网。带 Lightning 接口的 Apple 妙控键盘（`0x0267`）可通过蓝牙输入文字。开启 `ssh_usb_only=true` 后已验证 SSH 仅通过 USB 连接。蜂窝数据尚未移植。

这台设备只有 1 GB 内存。首次登录后，后台下载和频繁换页期间界面响应很慢。建议等下载结束后再逐个打开应用。详见[性能记录](macos12.md#首次登录后的性能)。

## 查看配置

在 Mac 上查看配置和本地记录，以下命令不会写入 iPad。

```sh
.venv/bin/python refract.py --device j86 list --target j86-macos12
.venv/bin/python refract.py --device j86 slots list
```

`--system macos12` 指向已有的系统记录。把 IPSW 放入目录后仍需单独创建记录，记录本身不会安装系统。
「待识别」表示当前 USB 连接还没有核对过系统卷。安装后留在 ramdisk 的控制台时，设备还没有启动 macOS。
