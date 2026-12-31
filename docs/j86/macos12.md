# J86 · macOS 12.6（实验性）

做法、已知问题和安装步骤同 [J85 的 macOS 12.6](../j85/macos12.md)，命令改用 `--device j86`。这里只写不同的地方。

## 实际验证

作者（#196）在一台 64 GB 的 A1490 上装在 s1（覆盖原机 iOS），原版 LLB，从 DFU 启动。

| 项目 | 结果 |
| --- | --- |
| 启动、设置助理、登录、桌面、终端 | 正常 |
| Wi-Fi | 能连能上网 |
| SSH | USB 可用；`ssh_usb_only=true` 时只监听本机地址 |
| 蓝牙 | 妙控键盘（Lightning，`0x0267`）能输入。显示已连接却不能输入，是内核里没有 `IOBluetoothHIDDriver`，现在各机型都带（只在这台上测过） |

**没试过**：睡眠唤醒、温控、扬声器、摄像头。蜂窝数据没有移植。

首次登录联网后，后台下载和换页会让界面明显变慢。

## 安装位置

`slots new macos12` 不写 `--slices` 时装到空闲的卷，原机 iOS 保留。写 `--slices 1/2` 会覆盖原机 iOS，s2 上的数据之后也可能打不开，先备份。
System 和 Data 各占一个卷。上面验证的是以前的单卷安装。

64 GB 的 A1490 上，双卷安装使用 s3（System）和 s4（加密 Data）。12.5.8 ramdisk 原先报 `unknown ioctl 0xc4084a3c`，18 个 firmlink 都没设成。
改为在主机上把 firmlink 写入镜像后，安装时 18 个全部通过验证。macOS 12.6 启动成功，保留的 iOS 12.5.8 也能正常启动。见 [J85](../j85/macos12.md)。

双卷上设置助理每一步都比较慢，和单卷时类似。能完成设置、创建账户并进入桌面。在 macOS 里用 `mount` 确认：`/dev/disk1s3` 只读挂载到 `/`，`/dev/disk1s4` 挂载到 `/System/Volumes/Data`，带 `protect` 标志。
重启进入原机 iOS 后再启动 macOS，能登录原账户，桌面上的测试文件也还在。两次启动都没看到 `mobileactivationd` 的崩溃报告。
Spotlight 能打开，两个卷都显示已开启索引，但两次启动后用 `mdfind` 按文件名搜索都没找到这个文件。
Wi-Fi 能连，网页能打开，蓝牙妙控键盘能输入。蓝牙妙控板能移动指针，按下可以点按，但双指滚动和轻点来点按没有反应。

这台测试时 USB-C 直连 Lightning 进 DFU 不稳定，用的是 USB-A 数据线（可经转接头）。
