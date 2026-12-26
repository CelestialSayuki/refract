# iPhone 6 Plus（N56）

设备 `n56`：N56AP / iPhone7,1，A8（T7000）。原机系统 iOS 12.5.8（16H88），新系统装在 s1 之外的独立 System / Data 卷上，原机 12 保留可启动。

默认从干净 J96 内核重建 KC，同时生成 iBSS、iBEC、DeviceTree、TrustCache 五个启动镜像。补丁在 `patches/device/t7000/`：跨系统共用的算法与设备资源放在根下，各系统的放在 `ios<版本>/`。

## 共同准备

```text
ipsw/iPhone_5.5_12.5.8_16H88_Restore.ipsw          # N56 原机系统，所有系统都需要
```

SSH ramdisk 需在 DFU 下生成一次（需联网）：

```sh
cd tools/SSHRD_Script && ./sshrd.sh 12.5.8
```

## iOS 13.7

目标 `n56-ios13`：J96 13.7 内核、N66 13.7 系统镜像，启动包包含硬件适配、DataB 解密和 checkra1n。`ipsw/` 里另外放：

```text
ipsw/iPhone_5.5_13.7_17H35_Restore.ipsw            # N66
ipsw/iPad_64bit_TouchID_13.7_17H35_Restore.ipsw    # J96
```

```sh
.venv/bin/python refract.py slots identify
.venv/bin/python refract.py all --system new:13
```

Touch ID 已接入 iOS 12 SEP 收发桥，录入未验证。iOS 13 用 `--data-protection none` 时需要自备 `state/n56/keybags.tar`，默认的 `encrypted` 不需要。技术结论见 [13.md](13.md)。

## iOS 14.8

目标 `n56-ios14`：J96 14.8 内核、N66 14.8 系统镜像，装在独立的 System14 / Data14 卷上，Data14 默认加密（`--data-protection none` 可改为不加密）。`ipsw/` 里另外放：

```text
ipsw/iPhone_5.5_14.8_18H17_Restore.ipsw            # N66
ipsw/iPad_64bit_TouchID_14.8_18H17_Restore.ipsw    # J96
```

设备进 DFU，执行一次即可装到当前阶段（含 checkra1n、Cydia 和 USB SSH），网页界面里系统选“新建 iOS 14.8”、阶段“端到端”效果相同：

```sh
.venv/bin/python refract.py slots identify
.venv/bin/python refract.py all --system new:14
```

| 已可用 |
| --- |
| 触屏、显示、Wi-Fi、蓝牙、基带、音频、震动、传感器、相机、健康、激活与 iCloud、越狱、NFC/Apple Pay、Apple Watch 配对、iCloud 备份（需加密 Data） |

Touch ID 默认开启，内核已接入 iOS 12 SEP 收发桥，包含初始化、录入和匹配的协议转换。录入未在原厂配对的指纹模块上验证。

16 GB 机型空间很紧，装之前请先看 [14.md](14.md) 的“空间”一节。现状、首次开机和技术细节都在这份文档里。

## iOS 15.8.8

目标 `n56-ios15`：J96 15.8.8 内核、N66 15.8.8 系统镜像，装在独立的 System15 / Data15 卷上，Data15 默认加密，越狱用 palera1n rootless（可选 rootful）。`ipsw/` 里另外放：

```text
ipsw/iPhone_5.5_15.8.8_19H422_Restore.ipsw           # N66
ipsw/iPad_64bit_TouchID_15.8.8_19H422_Restore.ipsw   # J96
```

先执行一次 `python3 -m patches.system.ios15.impl.rootfs.rootless_bootstrap` 下载越狱用的上游包。设备进 DFU，执行一次即可装完，网页界面里系统选“新建 iOS 15.8.8”、阶段“端到端”效果相同：

```sh
python3 refract.py slots identify
python3 refract.py all --system new:15
```

| 已可用 |
| --- |
| 触屏、显示、Wi-Fi、蓝牙、基带、音频、震动、充电、传感器、相机、健康、激活与 iCloud、iCloud 备份、NFC/Apple Pay、Apple Watch 配对、越狱（rootless/rootful、Sileo、SSH） |

Touch ID 未验证，外部报告原机指纹正常的设备录入失败，见 [15.md](15.md)。

## iOS 16.7.16

目标 `n56-ios16`：iOS 16 已不支持 A8 iPhone，内核用 tvOS 16.6 Apple TV HD（J42d，同为 A8）的内核，用户态用 iPhone 8 Plus 16.7.16，缺的驱动从 15 和 8 Plus 移植。装在独立的 System16 / Data16 卷上，Data16 默认加密，越狱用 palera1n rootless。`ipsw/` 里除 J96 的 15.8.8 外另外放：

```text
ipsw/AppleTV5,3_16.6_20M73_Restore.ipsw          # J42d
ipsw/iPhone_5.5_P3_16.7.16_20H392_Restore.ipsw   # iPhone 8 Plus
```

越狱上游包和 15 共用（`python3 -m patches.system.ios15.impl.rootfs.rootless_bootstrap`）。设备进 DFU，执行一次即可装完：

```sh
python3 refract.py slots identify
python3 refract.py all --system new:16
```

| 已可用 |
| --- |
| 触屏、显示、GPU、USB、Wi-Fi、蓝牙、基带、充电、音频、震动、NFC、相机、运动、接近传感器、激活、加密 Data、iCloud 备份、越狱（rootless、Sileo、SSH） |

现状和技术细节见 [16.md](16.md)。

## 更高版本（只做过调研，不能安装）

内核沿用 16 的做法取自 Apple TV HD。用户态取自 iPhone：17 起的 iPhone 镜像都是 arm64e，要像 [macOS 12](../j81/macos12.md) 那样改写成 arm64；机型身份仍是 N56 自己的，不用 iPad 镜像。

| 版本 | A8 内核 | iPhone 用户态 | 结论 |
| --- | --- | --- | --- |
| 17 | tvOS 17.6.1 | XS Max、11 Pro Max（414 点宽、@3x） | 先做这个。内核和系统用同一个版本号（17.6.1 两边都有）；只量过 17.0 的内核，它不认 slide v5 的缓存，新版内核应当认，待核对 |
| 18 | tvOS 18 | 同上 | 可行；内核支持 6GB 共享区和 slide v5，内存与存储更紧 |
| 26 | tvOS 26 | 11 Pro Max | 可行，1GB 内存下能不能用存疑；内核会跳过缓存里的认证指针，构建时要先改成普通指针 |
| 27 | 没有 | 11 Pro Max | 难度最高但不是做不了：要么用 tvOS 26 的 A8 内核带 27 的系统并补缺的接口，要么像 Air 1 那样把 A8 驱动搬进别的机型的 27 内核 |

比 macOS 12 多出来的活：磁盘上程序的指针链要转成内核认识的格式（新内核会自己做页内链接，不认 arm64e 的）；`pacga` 不能再一律改成 0（新 libobjc 拿它算类名哈希）；少量 FCMLA/FCADD 要补陷入模拟；LSE 指令约是 macOS 12 的 4 倍，跳板空间不够，只能挑热点。以上来自 macOS 26 和 iOS 27 的样本，17/18/26 的真机镜像还没看过。

16 端口里写死的地址可以自动搬到新内核，下面是离线实测（分母含施主内核自己的地址，那部分本来就不用搬）：

| 内核 | 函数配对 | 对照符号：对 / 没给 / 错 | 可直接换的写死地址 |
| --- | --- | --- | --- |
| 16.6 → 17.0 | 96997 | 4842 / 115 / 2 | 234 / 330 |
| 17.0 → 18.0 | 96278 | 4853 / 188 / 4 | 210 / 330（从 16.6 直接搬） |
| 18.0 → 26.0 | 99443 | 4795 / 403 / 5 | 178 / 330（从 16.6 直接搬） |

```sh
python3 -m patches.lib.epitaxy.carry 旧内核.raw 新内核.raw patches/device/t7000/ios16/impl/kc/*.py
```

## 功能

硬件驱动都在 `core` 里，不能关；能选的只有 `wifi`、`bluetooth`、`baseband` 和越狱（13、14 是 `checkra1n`，15、16 是 `palera1n`），默认全开，用 `--with` / `--without` 增减。`--patches` 单独覆盖 KC 选择；依赖自动补齐。

| 功能 | KC patch ID | 自动带入 |
| --- | --- | --- |
| 原机驱动（电源、充电、显示供电、面板、触摸、震动、音频） | `kc.native_drivers` | 基础 KC |
| `wifi` | `kc.wifi` | 基础 KC |
| `sep` | `kc.legacy_sep` | 基础 KC |
| `touchid` | `kc.touchid` | SEP |

## 进阶用法

多系统分区与启动见 [volumes.md](../volumes.md)。

<details>
<summary><b>构建与启动</b></summary>

```sh
python3 refract.py build --system 13
python3 refract.py boot --system 13
```

构建链：

```text
干净 J96 KC → 通用启动补丁 → 原机 12.5.8 驱动 → Wi-Fi → SEP 兼容 → Touch ID
           → complzss + watchtower → boot_KC.img4
```

DeviceTree 从 N56 iOS 12 与 N66 原始 JSONC 重建。

TrustCache 与同一次构建写入的 rootfs 配套，已安装设备继续使用自己的启动包，见 [13.md](13.md#trustcache-配套)。iBEC 内嵌 boot-args，默认不带 `-v` 和 `serial=3`；需要滚屏或串口日志时在网页选项里改，或用 `--bootargs` 覆盖。

</details>

<details>
<summary><b>Cherry-pick</b></summary>

```sh
# 查看只选 Wi-Fi、原机驱动时的实际补丁列表
python3 refract.py list --patches kc.wifi,kc.native_drivers
# 构建这两项 KC 补丁
python3 refract.py build --system 13 --patches kc.wifi,kc.native_drivers --workdir build/wifi-drivers
# 不带蜂窝基带
python3 refract.py build --system 13 --without baseband --workdir build/no-baseband
# 排查用：单独去掉一个补丁
python3 refract.py build --system 13 --exclude kc.touchid --workdir build/no-touchid
```

`--patches` 精确选择 KC，rootfs 继续使用 `--features` 的选择。`--patches ''` 生成基础 KC。GUI 中直接勾选需要的功能，执行顺序自动安排。

</details>

<details>
<summary><b>分步安装</b></summary>

System/Data 分区由系统记录决定（`slots list` 查看），干净设备上新建时为 s4/s5。

```sh
python3 refract.py ramdisk
python3 refract.py extract-im4m
python3 refract.py install --system 13
python3 refract.py build --system 13
python3 refract.py boot --system 13
```

默认 Data 启用加密内容保护，安装流程会自动创建 systembag。Cydia 随 `checkra1n` 功能安装，需要联网下载，首次开机约 30 秒后自动完成配置。

IPSW 已经在别处、不想自动下载到 `ipsw/` 时，可显式传入路径：

```sh
python3 refract.py install --system 13 \
  --n66-ipsw /path/to/iPhone_5.5_13.7_17H35_Restore.ipsw \
  --j96-ipsw /path/to/iPad_64bit_TouchID_13.7_17H35_Restore.ipsw
```

</details>
