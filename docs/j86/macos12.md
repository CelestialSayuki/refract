# J86 上的 macOS 12.6（实验性）

[Installation and boot guide (English)](macos12.en.md)

J86 与 [J85](../j85/macos12.md) 共用 A7 的单卷配置。以下三个文件来自 Apple，放在 `ipsw/` 中。

| 文件 | 用途 |
| --- | --- |
| `iPad_64bit_12.5.8_16H88_Restore.ipsw` | J86 设备树、触摸参数及 A7 驱动 |
| `iPad_64bit_TouchID_15.8.8_19H422_Restore.ipsw` | J96 内核和用户态组件、J97 卷表 |
| `UniversalMac_12.6_21G115_Restore.ipsw` | macOS 12.6 的系统镜像 |

## 已核对

- 16H88 的 BuildManifest 将芯片 0x8960、板号 0x0C 对应到 j86ap。J85 和 J86 共用 `kernelcache.release.ipad4b`，设备树各自独立。
- 两台的触摸匹配名都是 `multi-touch,j85`。J86 取原机镜像的 `J86.mtprops`，蓝牙配置用 `iPad4,5`。两个机型各自缓存。
- J86 有 `baseband,n41`。原机快照保留 Mav7Mav8 固件目录。设备端的个性化文件仍须从本机取得。
- 在一台 64 GB 的 J86 上，系统文件已写入 s1，五个启动组件已构建。通过 ramdisk 只读挂载 s1，确认 SystemVersion 为 macOS 12.6（21G115），Finder、launchd、图形偏好和仅限 USB 的 SSH 标记均已写入。s2 保留为原机加密 Data，未挂载。
- 保留原版 LLB，手动进入 DFU 后从 Mac 引导。首次尝试回到恢复模式，重新启动引导进程后进入语言选择界面。通过 USB 核对 `sw_vers` 和 `hw.model`，分别为 macOS 12.6（21G115）和 iPad4,5。设置 `ssh_usb_only=true` 后确认 SSH 只监听 127.0.0.1 和 ::1 的 2222 端口。
- 已完成首次设置并登录桌面，终端可运行。已验证 Wi-Fi 连接和互联网访问。蜂窝数据尚未移植，触摸操作、睡眠唤醒和温控仍需单独验证。关机或重启后需要再次从 Mac 引导。

## 蓝牙键盘

在 J86 上实测，带 Lightning 接口的 Apple 妙控键盘（`0x0267`）能通过蓝牙输入文字。旧内核只有 `IOBluetoothFamily`，蓝牙显示已连接，但系统没有注册键盘。J86 现在额外移植 `IOBluetoothHIDDriver`。同时移植 `AppleHSBluetoothDriver` 的测试内核在连接键盘时发生过内核崩溃，因此未采用。

已安装 macOS 的设备更新代码后，在 Mac 上运行一次 `.venv/bin/python refract.py --device j86 --system macos12 build --allow-experimental`，下次照常用 `boot` 引导。无需重装系统。

## 首次登录后的性能

这台 J86 有 1 GB 内存，系统可用总量约 972 MiB。首次登录并连接 Wi-Fi 后，界面出现明显延迟。当时 `mobileassetd`、`nsurlsessiond` 和 `softwareupdated` 在后台活动，系统卷仍有约 45 GiB 空闲空间。

一次 17 秒的采样中，`vm_stat` 记录了约 158 MiB 的页面换入和 243 MiB 的页面换出（按每页 4096 字节计算）。这是当时的换页量，后台任务结束后的性能仍待测量。建议等下载结束后再逐个打开应用，减少同时打开的浏览器标签页。

## 恢复中断的安装

若已完整写入系统文件（工作目录中有 `.checkpoints/@rootfs-stream-complete`），但在 `rootfs.finish` 报 `Ramdisk` 没有 `test` 方法，更新代码后在同一工作目录接着执行 `patch-rootfs` 和 `build`。重跑 `all` 会重建系统卷。

## 分区与风险

系统记录保留两个编号。单卷布局只在 System 卷存放 macOS 和用户数据，第二个编号仅预留。设备树只给 System 写入卷号。
若将 System 指向原机 s1，实际安装会覆盖 iOS，s2 上的数据也可能无法再访问。操作前请另行备份个人数据，原机固件快照不能用于恢复个人文件。

保留 A7 禁止设置默认进入 DFU 的限制。
