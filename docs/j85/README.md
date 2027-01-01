# iPad mini 2 Wi-Fi 版（J85）

设备 `j85`：J85AP / iPad4,4（A1489），A7（S5L8960X）。原机系统 iOS 12.5.8（16H88）。

**状态：iPadOS 15.8.8 已在一台 A1489 上启动，触摸、Wi-Fi、蓝牙、扬声器、前后相机、旋转正常；睡眠唤醒还没核对。13.7、14.8 由用户上机确认能用（[#164](https://github.com/CelestialSayuki/refract/issues/164)），没有逐项功能清单。16.7.16 由用户上机确认能进桌面（[#197](https://github.com/CelestialSayuki/refract/issues/197)），低功耗蓝牙正常；扬声器驱动后来才补上，没有上机，经典蓝牙搜不到设备。** 做法全部沿用 [J72](../j72/README.md)，见 [13.md](../j72/13.md)、[14.md](../j72/14.md)、[15.md](../j72/15.md)、[15-17.md](../j72/15-17.md)。macOS 12.6 是实验性的，见 [macos12.md](macos12.md)。

    python3 refract.py all --target j85-ios15 --system new:15      # 13、14 换掉两处数字

`ipsw/` 里需要：

```text
ipsw/iPad_64bit_12.5.8_16H88_Restore.ipsw             # 原机，和 J72 同一份
ipsw/iPad_64bit_TouchID_15.8.8_19H422_Restore.ipsw    # J96，同时提供 J97 的设备树
ipsw/iPad_64bit_TouchID_14.8_18H17_Restore.ipsw       # 装 14 时用
ipsw/iPad_64bit_TouchID_13.7_17H35_Restore.ipsw       # 装 13 时用
```

14、15 只用 13.7 的内核搬驱动，没有整包会自动单独下载那一个文件。

## 和 J72 不同的地方

- 内核：两台的 12.5.8 内核各有 178 个 kext，只差两个。13～15 的驱动代码仍从 J72 的内核搬（移植配置里的地址按它写），所以两台共用一套配置。
  - 触摸参数：`AppleMultitouchSPIC1F14`（`multi-touch,j85`），从 J85 自己的内核取（`PERSONALITY_SOURCE`）。
  - 扬声器功放：CS35L19，13.7、14.8、15.8.8 都自带驱动，剥驱动时按机型定义的 `amp` 留下；16 的底座是 tvOS 内核，没有它，整套驱动改从 J85 自己的内核搬，登记的地址由 `device/s5l8960x/kc/board.py` 换过去，没有上机。J72 是 MAX98711。
- 没有基带，不装基带相关的补丁。
- 蓝牙、相机能力、机型文件按 `devices/j85.py` 的机型名和 `product_id` 取。
- 运动传感器：CoreLocation 的硬件枚举是 0x2b（J72 是 0x26），12.5.8 到 15.8.8 按 product-id 都是这个值；12.5.8 和 13.7 的 locationd 给两台的能力掩码相同，14、15 要补表里自己那一格。

## 15、16 的扬声器保护

15.8.8、16.7.16 的声音插件 VirtualAudio 删了 J85 的通路设置（J71、J72 还在），功放有驱动就能出声，但没有扬声器保护和音效处理，音量 100% 时功放开到 +12 dB，有烧坏扬声器的风险；一台实机最大音量时扬声器发烫、失真。`rootfs.speaker` 把 J85 接到 J71 的设置上，仍读本机的声音文件，两项音量值照 12.5.8 改回，防风噪和 TTY 两个开关也补上，见 `device/s5l8960x/rootfs/speaker.py`。

- 15 上机验证过（不含后来补的防风噪和 TTY 开关，用 bindfs 盖在原文件上，没有重装系统）：日志有 `spp2`（扬声器保护）和 `j85_speaker_general`，功放固定 0 dB，播放正常，语音备忘录录音、回放正常（`j85_top_mic_general`），mediaserverd 没有崩溃。
- 没试：16 全部、写进系统卷的版本、Siri、通话、耳机、长时间大音量。蓝牙能出声。
- 13、14 三台的设置都在，不用改；J71、J72 到 16 都还在。以上是对照系统文件得出的。

## 上机已核对

- DFU、gaster、iBSS/iBEC 解密、12.5.8 SSH ramdisk 正常。
- `slots identify`：s1 System（16H88）、s2 Data（加密），没有别的卷，和 J72 的写法一致。
- 15.8.8：能启动，触摸、Wi-Fi、扬声器（CS35L19，新系统的驱动配原机的参数）、前后相机、蓝牙、旋转正常。
- 16 GB 机型容器 16.0 GB，原机 System 占 4.3 GB；15.8.8 系统镜像实占约 6.8 GB，和 12 并存要先腾空间。

## 未解决：设成默认进 DFU 后起不来

- `refract.py llb dfu` 写入成功并读回一致，设备也会自己回到 DFU。
- 此后 iBSS、iBEC 都能发过去，但设备一直停在 DFU，没有出现 Recovery。15 的启动包和之前能用的 12.5.8 ramdisk 都一样。
- 写回原版 LLB 要先进 ramdisk，这条路走不通。换 logo 时起不来，恢复原版 LLB 后重装 15 一次就启动成功，所以问题出在 LLB 换成 logo；具体机理未确认。
- 能恢复的办法：按 Home + 电源强制重启一次（清掉 gaster 状态，否则 Finder 报 2005），再用 Finder 恢复 12.5.8。会清空设备，已实机验证。
- 后来有一台 LLB 是 logo 的 J85，给 gaster 打上刷缓存的补丁后能从 DFU 启动 macOS；是不是同一个原因没有对照过，见 [macos12.md](macos12.md)。
- 因此 `llb dfu` 在 A7 机型上都已禁用（机型定义里的 `llb_dfu_blocked`），`llb restore` 仍可用。

## 上机要看

- 15：睡眠唤醒（只试过短暂锁屏）、录像。
- 13、14：全部，先看能不能进桌面，再看触摸、扬声器、自动旋转、前后相机。

蜂窝版 [J86](../j86/README.md) 只有实验性的 macOS 12.6，J87 没有适配。
