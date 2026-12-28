# J82 · macOS 12.6（实验性）

iPad Air 2 Wi-Fi + Cellular（`iPad5,4` / `j82ap`）上的 macOS 12.6（21G115）。移植做法沿用
[J81 的 macOS 12.6 移植](../j81/macos12.md)：内核、系统盘和用户态与 J81 相同，使用 J82 自己的
DeviceTree、SEP 固件、机型身份、图标和扬声器原机调音。

## 实际验证

2026-12-28 在一台 64 GB 的 J82 上，从 DFU 写入空闲的
`s7` / `s8`，保留 s1–s6 的原机 iPadOS 15.8.8。通过 Refract 签名并发送启动链后：

- 进入 macOS 12.6（21G115），`uname -a` 为 Darwin 21.6.0 `REFRACT_ARM64_T7000`，
  `sysctl -n hw.model` 为 `iPad5,4`，`kern.bootargs` 以 `rd=disk1s7` 开头。
- 到首次设置助理（`_mbsetupuser`）并在其中完成本地账户设置，进入桌面；`WindowServer`、
  `loginwindow`、Dock、Finder 正常运行，用户为本地管理员。
- 显示器在线，2048×1536，UI 1024×768；`/dev/uart.bluetooth`、`/dev/cu.BLTH` 存在，
  Speaker 的 `is private` 为 Yes；VM 卷已挂载，交换文件前缀为 `/System/Volumes/VM/swapfile`。
- WindowServer/loginwindow 的 jetsam 上限为 1536 MB 软限制；未发现 panic。
- Wi-Fi 能扫描到网络；未验证关联和持续网络使用。
- 通过 USB `iproxy` 的 root SSH 可登录，`refract-sshd` 使用 Refract 生成的密钥。

这只验证了启动、显示、基础触控/设置流程和 SSH；不表示 J81 文档里的所有功能都已在 J82 上验证。

## 原机分区和与 J81 的差别

- 实机卷表：s1 System、s2 Data、s3 Baseband Data、s4 Hardware、s5 Preboot、s6 Update。
  蜂窝版多出基带数据卷；macOS 不做蜂窝通信，**未移植基带**，s3 不格式化、不删除。
- 内核、iBSS/iBEC 和系统镜像在 Apple IPSW 中与 J81 共用；DeviceTree 和 SEP 固件不同。
- `dt.speaker_safety` 所需的 `speaker-config` 与 J81 相同。iPadOS 的扬声器保护参数位于
  `Library/Audio/Tunings/J82/AU/j81-aufx-spp3-appl.plist`，名字仍以 j81 开头但 SHA-256 与 J81 相同。
- macOS 的 MobileDevices 图标使用 `com.apple.ipad-air2-wwan-*`，与 J81 的 `wifi-*` 不同；
  补丁按实际 `model-code`/`UTTypeIconFile` 选择，不能写死 J81 的 wifi 图标。
- Apple ID 的 `akd` 身份应报 `J82AP`，不是 `J81AP`。

## 使用

两份 IPSW 与 J81 相同。DFU 和分区识别后，把 macOS 装到空闲卷（本机实测为 s7/s8）：

```sh
.venv/bin/python refract.py --device j82 init --allow-experimental
.venv/bin/python refract.py --device j82 ramdisk --allow-experimental
.venv/bin/python refract.py --device j82 slots --allow-experimental identify
.venv/bin/python refract.py --device j82 slots new macos12 --slices 7/8
.venv/bin/python refract.py --device j82 slots --allow-experimental install macos12
# 重新进入 DFU 后：
.venv/bin/python refract.py --device j82 slots --allow-experimental boot macos12
```

J82 和 J81 的系统编号都叫 `macos12`，同一台主机若接了两台设备，务必保留 `--device j82`。
安装前照 [J81 文档](../j81/macos12.md) 的警告操作。双系统默认不启用 kbtoken，Touch ID 解锁不可用；
在 iPadOS 里不要改锁屏密码或 Touch ID；不要启用 FileVault。此移植仍没有持续温控，长时间满载有风险。
