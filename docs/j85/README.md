# iPad mini 2 Wi-Fi 版（J85）

设备 `j85`：J85AP / iPad4,4（A1489），A7（S5L8960X）。原机系统 iOS 12.5.8（16H88）。

**状态：iPadOS 15.8.8 实验性。已在一台 A1489 上启动，触摸、Wi-Fi、蓝牙、扬声器、前后相机、旋转正常；睡眠唤醒还没核对。** 做法全部沿用 [J72](../j72/README.md)，见 [15.md](../j72/15.md)、[15-17.md](../j72/15-17.md)。

    python3 refract.py all --target j85-ios15 --system new:15 --allow-experimental

`ipsw/` 里需要：

```text
ipsw/iPad_64bit_12.5.8_16H88_Restore.ipsw             # 原机，和 J72 同一份
ipsw/iPad_64bit_TouchID_15.8.8_19H422_Restore.ipsw    # J96，同时提供 J97 的设备树
```

## 和 J72 不同的地方

- 内核：两台的 12.5.8 内核各有 178 个 kext，只差两个。驱动代码仍从 J72 的内核搬（移植配置里的地址按它写），所以两台共用一套配置。
  - 触摸参数：`AppleMultitouchSPIC1F14`（`multi-touch,j85`），从 J85 自己的内核取（`PERSONALITY_SOURCE`）。
  - 扬声器功放：CS35L19，15.8.8 自带驱动，剥驱动时留下（`native_build.py` 的 `AMPS`）。J72 是 MAX98711。
- 没有基带，不装基带相关的补丁。
- 蓝牙、相机能力、机型文件按 `devices/j85.py` 的机型名和 `product_id` 取。
- 运动传感器：CoreLocation 的硬件枚举是 0x2b（J72 是 0x26），12.5.8 和 15.8.8 按 product-id 都是这个值；12.5.8 的 locationd 给两台的能力掩码相同。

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
- 因此 `llb dfu` 在 J85 上已禁用（`devices/j85.py` 的 `llb_dfu_blocked`），`llb restore` 仍可用。

## 上机要看

- 睡眠唤醒（只试过短暂锁屏）、录像。

J86（蜂窝版）、J87 没有适配。
