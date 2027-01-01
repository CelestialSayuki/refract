# J85 · macOS 12.6（实验性）

iPad mini 2 Wi-Fi 版（`iPad4,4` / `j85ap`，A7，1 GB 内存）上的 macOS 12.6（21G115）。内核用 J96 iPadOS 15.8.8（19H422）的，
A7 驱动从 12.5.8 搬（和 [iPadOS 15](../j72/15.md) 同一套），用户态是 macOS 12.6。通用做法见 [J81 的 macOS 12.6](../j81/macos12.md)，这里只写不同的地方。

## 实际验证

2026-12-28、29 在一台 16 GB 的 A1489 上，从 DFU 启动。这台原机停在 12.5.5（16H62），所以机型定义的 `accept_builds` 也认这个版本。

| 项目 | 结果 |
| --- | --- |
| 启动、设置助理、登录、桌面 | 正常，走完了建账户 |
| 触摸、屏幕键盘 | 正常；窗口红黄绿按钮放大了触摸范围，吸附半径用 14 pt（默认 8 pt 在这块屏上不够） |
| 显示 | 半透明、圆角、阴影正常，GPU 没有挂起 |
| Wi-Fi | 能连能用；信号弱（-83 dBm）时慢，没在路由器旁边复测 |
| SSH | USB 可用 |
| 电池 | 电量、充电状态、电压、电流、温度、循环次数约 20 秒更新一次 |

**没试过**：蓝牙、扬声器、麦克风、摄像头、自动旋转、充电提示音（崩溃已修，没有插拔核对）。

**全新安装没有用当前代码走过。** 这台是用改到新目录结构之前的代码装的，之后逐个更新文件；内核和设备树由当前代码构建并启动过。

**上面的结果都是 System 和 Data 同一个卷时的。** 现在只装双卷，和 J81 一样：System 只读，Data 单独一卷、加密。[J86](../j86/macos12.md) 已经用双卷进入桌面，J85 还没有实机验证。
以前装的单卷要重新安装，Data 不能保留，先备份。装好后先看：

- 开机能不能挂上 Data（要等 SEP 启动，这台上超过 15 秒）；
- `mobileactivationd` 有没有反复崩溃，聚焦搜索能不能用；
- 和原机 12.5.8 并存时，原机还能不能直接开机（System、Data 带 role，见 [volumes.md](../volumes.md)）。

## 已知问题

- **双卷安装**：12.5.8 ramdisk 的 APFS 不支持 `FSIOC_FIRMLINK_CTL`。优先在 macOS 主机上把 firmlink 写进 APFS 镜像，整卷写入空的 System。
  走不了整卷写、只能逐个文件写时，搬完 Data 后用 `refract-firmlinks` 离线设：挂着时 `--mark` 写等长的占位属性，卷全卸下后 `--raw`
  把名字换成真的、给目录打标志（`rootfs/firmlinks_raw.h`）。后一条路只在 Mac 上用真卷验证过（`fsck_apfs` 和 macOS 的驱动都认），**没有上机**。
- **睡眠后回不来**：验证机的 LLB 位置是 logo（默认进 DFU），唤醒要经过 LLB，于是掉进 DFU，黑屏、按键没反应，没保存的东西会丢。
  原版 LLB 下能不能正常睡眠唤醒没试过。电池供电时闲置几分钟会自动睡眠。
- **没有持续温控**：thermalmonitord 没有这台的模型，和 J81 一样，不要长时间满载。
- **内存只有 1 GB**：同时开几个大程序会因内存紧张被系统结束。交换文件在同一个 16 GB 容器里，磁盘快满时更容易出现
  （`vm-compressor-space-shortage`），留出空间。后台分析、Siri、查找等任务默认停掉。
- 刚登录后几分钟负载很高，操作会慢。

## 默认进 DFU

[README](README.md) 记录过 LLB 换成 logo 后起不来。验证机的 LLB 一直是 logo，打上 `tools/patches/gaster-a7-cache-flush.patch` 后 macOS
多次从 DFU 正常启动。两件事是否同一个原因没有对照试过，12.5.8 ramdisk 在这种状态下能不能进也没试，所以 `llb_dfu_blocked` 保留。

## 和 J81 不同的地方

补丁和 iPad Air 2、iPad mini 4 共用 `patches/system/macos12`，`patches/device/s5l8960x/macos12` 只放 A7 不同的。
内核补丁的地址按 Air 2 的内核写，构建时换算；A7 的 GPU、显示驱动在 `kc/moved.py`、`kc/xnu_sites.py`。
公用的步骤默认都带。只排除跟硬件有关、A7 上还没做的（睡眠内存、横屏 logo、扬声器、自动旋转、iPadOS 15 的激活），列在 `ports/s5l8960x.py` 的 `exclude`。
Home 键与电源键、亮度下限、Refract.app、iPad Apps.app、CPU 分账、`/.vol`、nullfs 等 2027-01-02 起带上，只离线构建过，没有上机。

内核、设备树：

- `kc.base`：J96 内核一次做完旧 SEP、旧 ANS 兼容和 A7 驱动搬入，后面的步骤按搬完驱动的内核写地址。
- `kc.art_wait`：12.5.8 的 SEP 启动超过 15 秒，AppleSEPARTStorage 等不到端点会 panic，延长等待。

用户态：

- `rootfs.finish`：A7 没有 Hardware 卷，加一条 firmlink 把 `/System/Volumes/Hardware` 放到 Data 上。
- `rootfs.ipados`：显卡驱动用 12.5.8 的 AGXMetalA7 和它的编译器，Metal 前端用 iPadOS 15.8.8 的。`agx/agx_shim.c` 补 macOS 要而 A7 驱动没有的接口。
- 圆角：A7 支持帧缓冲读取，要如实上报，否则圆角和遮罩画错。
- 阴影：WindowServer 的阴影着色器用 `clamp_to_zero` 采样 IOSurface，A7 上会读无效地址，GPU 每 3.2 秒挂起一次。换成自己判断边界的着色器。
  临时关掉：`notifyutil -s com.refract.agx.shadow 1 && notifyutil -p com.refract.agx.shadow`，重启后恢复。
- `malloc_pages`（共享缓存）：A7 内核页 4 KB、用户页 16 KB，libmalloc 按内核页归还内存会清掉同页里还在用的数据，改成按用户页。
- `rootfs.gasgauge`：iPadOS 的电量计插件由 UserEventAgent 加载。只报电池温度给温控的 `AppleHDQGasGaugeHID.plugin` 没搬。

## 使用

`ipsw/` 里需要 12.5.8（16H88）、`iPad_64bit_TouchID_15.8.8_19H422_Restore.ipsw` 和 `UniversalMac_12.6_21G115_Restore.ipsw`。
先跑一次 `python3 tools/setup.py`，它会给 gaster 打上 A7 的补丁并重编。安装步骤和警告见 [J81 文档](../j81/macos12.md)，命令加 `--device j85 --allow-experimental`。
16 GB 机型放不下 iPadOS 和 macOS 两套系统，装之前先备份。

```sh
python3 refract.py --device j85 --system macos12 build --allow-experimental
python3 refract.py --device j85 --system macos12 boot --allow-experimental     # 每次开机都要从电脑启动
```
