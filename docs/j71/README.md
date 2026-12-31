# iPad Air Wi-Fi 版（J71）

设备 `j71`：J71AP / iPad4,1（A1474），A7（S5L8960X）。原机系统 iOS 12.5.8（16H88）。

**状态：iPadOS 13.7、14.8、15.8.8 由用户上机确认能用（[#164](https://github.com/CelestialSayuki/refract/issues/164)），没有逐项功能清单。16.7.16 和 J72 同一套，没有单独上机。** 做法全部沿用 [J72](../j72/README.md)，见 [13.md](../j72/13.md)、[14.md](../j72/14.md)、[15.md](../j72/15.md)、[16.md](../j72/16.md)、[15-17.md](../j72/15-17.md)。

iPadOS 17 和 18 目前只能[离线准备机型配置](../air1-prepare.md)。用 `python3 refract.py prepare --target j71-ios17` 查看所需文件，18 改用 `j71-ios18`。两版分别使用 J71b、J171 的机型表，均不能安装或启动。

    python3 refract.py all --target j71-ios15 --system new:15      # 13、14 换掉两处数字；16 也一样

`ipsw/` 里需要的和 [J85](../j85/README.md) 相同，原机那份 IPSW 三台共用；16 用的见 [J72 的 16.md](../j72/16.md)。

## 和 J72 不同的地方

12.5.8 的 IPSW 里两台用同一份内核、iBSS、iBEC、LLB 和系统镜像，只有设备树和 SEP 固件不同。设备树逐项比过：

- 没有基带，不装基带相关的补丁。
- `product-id` 不同，蓝牙和 CoreLocation 按它认机型：CoreLocation 的硬件枚举是 0x25（J72 是 0x26）。
- Wi-Fi 模块是 `syrah`（J72 是 `dureza`），固件在原机 `usr/share/firmware` 里，整目录搬。
- 相机 `sensor-type` 是 0x20（J72 是 0x21），能力表用原机 `J71` 目录里的。
- 触摸没有差别：两台的设备树写的都是 `multi-touch,j72`。

## 装 16 要看

先核对 `slots identify` 的卷表是不是 s1 System、s2 Data，再看能不能进桌面，然后是触摸、Wi-Fi、蓝牙、扬声器、前后相机、旋转、睡眠唤醒。

`llb dfu` 和其他 A7 机型一样禁用，原因见 [J85](../j85/README.md)。J73 没有适配。
