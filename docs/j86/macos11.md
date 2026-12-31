# J86 · macOS 11.6（实验性）

iPad mini 2 蜂窝版（`iPad4,5` / `j86ap`，A7，1 GB 内存）上的 macOS 11.6（20G165）。内核用 J96 iPadOS 14.8（18H17）的，两者同是 Darwin 20.6；
A7 驱动从 12.5.8 搬，和这台的 iPadOS 14.8 同一套；用户态是 macOS 11.6。通用做法见 [J81 的 macOS 12.6](../j81/macos12.md)，这里只写不同的地方。

## 实际验证

2026-12-28 到 30 在一台 128 GB 的 A1490 上，从 DFU 启动，**用的是整理前的代码**，下表的结果都来自这几天。

12-31 用当前代码建出来的设备树和内核又启动了一次，系统盘仍是整理前的文件：能登录到桌面，触摸手势、屏幕键盘、Wi-Fi、声音、蓝牙、摄像头、废纸篓的服务都在运行，
没有内核崩溃；只自动检查了服务，没有逐项手动试。**当前代码建出来的系统文件还没有上机。** 和早先那份比：

- 设备树：各属性的值和上机那份相同，差别只有安装的分区号；
- 内核：大小相同，234 个驱动次序相同；驱动代码只有两条指令不同，都来自主干后来的改动，LSE 模拟换成主干现在的版本；
- 系统文件：改写后的 4887 个系统文件和早先那份只差 3 个（bluetoothd 见下；apsd、akd 去掉了早先试过的 Apple 服务身份改动，从来没有用它连过 Apple），
  显卡、电量计、H6ISP 的代码和数据逐字节相同；自己编的程序按当前源码重编。触摸插件、屏幕键盘、按键、摄像头因此带上了主干后来的改动。启动脚本为了能给别的机器用重写过，只核对了语法，磁盘那份另有测试。

也没有用当前代码从头装过一次：这台是分多次装上去的。

| 项目 | 结果（整理前的代码） |
| --- | --- |
| 启动、设置助理、登录、桌面 | 正常，走完了建账户 |
| 触摸、双指滚动、右键、屏幕键盘 | 正常 |
| 显示 | 1536×2048，HiDPI；Metal 正常，没带 OpenGL |
| Wi-Fi | 能连，密码能存进钥匙串，重启后自动连上 |
| 声音 | 扬声器、麦克风、音量键正常 |
| 前后摄像头 | 能出画面，方向跟着屏幕 |
| 电源键、Home 键 | 短按锁屏并关屏，再按或点屏幕亮起 |
| 蓝牙 | 开机自动打开，能和蓝牙音箱配对、连接；音箱出声没有得到确认 |
| 电池 | 电量、充电状态、电压、电流、温度会更新 |
| 废纸篓、DMG | 正常 |
| SSH | USB、Wi-Fi 都可用 |

**没试过**：睡眠唤醒（故意禁止了）、关机和重新启动、AirDrop、耳机、蜂窝数据、Apple ID。

## 已知问题

- **每次开机都要从电脑经 DFU 启动**；直接重启回到原机的 iOS。
- **睡眠是禁止的**：睡下后能不能唤醒没验证过。5 分钟不用会关屏，机器还在跑，电池掉得比 iPadOS 快。
- **没有转屏**：触摸和摄像头会跟着 WindowServer 的方向走，但没有带切换方向的界面和自动旋转。
- “关于本机 → 储存空间”是空条；访达里的数字是对的。
- JavaScript 只能解释执行：14.8 的内核不给 JIT 内存，见 `rootfs/jsc.py`。网页会慢。
- 1 GB 内存同时开几个大程序会很慢，也可能有程序被系统结束。登录后头几分钟尤其慢。
- 声音设置的输入设备里会多出一个扬声器（功放的测量通道）。
- WindowServer 用 `MallocMediumZone=0` 启动，绕开 libmalloc 的一次崩溃，根因没有查实。

## 对原机 iOS 的保护

原机系统和 macOS 在同一个 APFS 容器里，下面几处是为了不碰它：

- `startup/disks.sh`：打开 diskarbitrationd 之前关掉自动挂载，并把容器里其余每个卷按 UUID 写进 fstab（`ro,noauto`）。少一样就不开；
  打开后再盯 40 秒，真有别的卷被挂上就关掉服务并卸载。测试见 `core/test_macos11_disks.py`。
- 不启动 keybagd：安全芯片里的密钥和原机共用。macOS 的卷也就不加密，**不要打开文件保险箱**。
- bluetoothd 不写 NVRAM（`fixups.py`、`kc/bluetooth.py`）。

## 启动次序

launchd 只自动载入十来个基本服务（`system/macos11/rootfs/finish.py`），其余由 `startup/startup.sh` 按试出来的次序打开。
日志在 `/Library/Refract/startup/startup.log`。开机半路断掉时会留下 `/Library/Refract/startup/stopped`：下次开机只有 SSH，
看完 `startup.log.last` 再删掉它；想停用整套就自己建一个。蓝牙另有一道同样的保险，跳过一次后会自己重试。

全部系统服务一起交给 launchd 在 1 GB 内存上没有试过。

## 和 J85 的 macOS 12.6 不同的地方

- 内核借 14.8 的，补丁地址在 `patches/device/s5l8960x/macos11/kc/kc_sites.py`。只看芯片、不看有没有基带，但 J85 没有试过，也没有写进 `ports/j85.py`。
- 蓝牙驱动用 macOS 自己的串口驱动（`kc/bluetooth.py`）：12.5.8 的 BlueTool 先给芯片装固件，再用一个系统调用通知内核接手。
- `kc/mac_graphics`、`kc/audit_sessions`：macOS 图形框架和图形登录要的内核接口。
- 触摸、摄像头、按键、屏幕键盘的源码和 macOS 12 共用，只给 11 用的部分在 `REFRACT_MACOS11` 里，macOS 12 编出来的目标文件不变。

## 使用

`ipsw/` 里需要：

```text
ipsw/iPad_64bit_12.5.8_16H88_Restore.ipsw             # 原机
ipsw/iPad_64bit_TouchID_14.8_18H17_Restore.ipsw       # 内核、电量计和摄像头的用户态
ipsw/UniversalMac_11.6_20G165_Restore.ipsw            # macOS
```

装之前先备份。系统镜像实占约 14 GB，会在原机的容器里新建一个卷，不删原机系统。

```sh
python3 refract.py all --target j86-macos11 --system new:macos11 --allow-experimental
python3 refract.py boot --target j86-macos11 --allow-experimental      # 之后每次开机
```
