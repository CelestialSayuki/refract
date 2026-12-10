<div align="center">

<img src="docs/assets/logo.png" width="160" alt="Refract">

# Refract · N61

**iPhone 6 上的 iOS 16.7.16**

> *A million stories come to an end, and a million stories go on, retold.*
>
> — Arcaea

简体中文 · [English](README.en.md) · [繁體中文](README.zh-TW.md) · [日本語](README.ja.md)

![Host](https://img.shields.io/badge/Host-macOS%20%2B%20Xcode-30363D?style=flat-square)
![Device](https://img.shields.io/badge/Device-iPhone%206%20(n61)-0071E3?style=flat-square)
![System](https://img.shields.io/badge/iOS-16.7.16%20(20H392)-000000?style=flat-square&logo=apple&logoColor=white)
![License](https://img.shields.io/badge/License-GPL--3.0-blue?style=flat-square)

[支持的设备](#支持的设备) · [不包含固件](#不包含固件) · [现状](#现状) · [快速开始](#快速开始) · [这个端口做了什么](#这个端口做了什么) · [已知问题](#已知问题) · [参与开发](#参与开发)

</div>

---

2019 年 iOS 13 把 A8 划进了停止支持名单。iPhone 6 的故事本该在那里收笔，可硬件还在，屏幕还亮，A8 认的指令集也一条没少。于是换一条路：内核借同代躯壳，用户态借同名屏幕，驱动从上一代一件件搬回来，系统装在原机 iOS 12 旁边的独立卷上。DFU 里递一句 `bootx`，玻璃后面就又是新的界面。

同一个 SoC，同一块屏，不同的系统——光穿过旧玻璃，方向偏折了，仍是同一束光。

## 这是什么

本仓库是 [Refract](https://github.com/CelestialSayuki/refract) 的 **N61（iPhone 6）端口**：在上游框架上补齐 `n61-ios16` 目标——机型定义、设备树基底、内核集合补丁、rootfs 补丁与 dyld cache 重签全部按 iPhone 6 的硬件重做，安装流程与上游一致。

每个目标是“设备 × 系统”，例如 `n61-ios16`。设备、系统与移植配置分开描述，新增设备只需要加自己的配置和补丁，见[代码结构与新增设备](docs/patch-layout.md)。

> [!WARNING]
> 本工具会在设备上新建卷并写入系统，操作前请自行备份。DFU / checkm8 流程中途断电，设备可能停在恢复模式，需要用原版 IPSW 刷回。本项目与 Apple 无关，按现状提供，风险由使用者自行承担。

## 支持的设备

| 设备 | 芯片 | 原机系统 | 已移植系统 | 文档 |
| --- | --- | --- | --- | --- |
| iPhone 6（`n61` / iPhone7,2 / n61ap） | A8（t7000） | iOS 12.5.8（16H88） | **iOS 16.7.16（20H392）** | [docs/n61/16.md](docs/n61/16.md) |

iPhone 6 是 1 GB RAM、4.7" 750×1334 的 A8 机型。它和 iPhone 6 Plus 同 SoC，但不同屏、不同触摸芯片、不同 Wi-Fi 模块（BCM4345 / `tempranillo`），因此 N56 的机型文件与能力表不能直接沿用。

上游的 N56（iPhone 6 Plus）目标与文档仍然保留，见 [docs/n56](docs/n56/README.md)；本仓库的改动集中在 `n61` 这条线上。

## 不包含固件

**这个仓库不含任何固件，也不分发固件。** 只有工具链、补丁、机型配置和文档。

- 不含 IPSW、iBSS/iBEC/LLB、SEP 固件、基带固件、Wi-Fi / 蓝牙固件（含 `tempranillo.*`、B1 包）、rootfs 与 dyld shared cache；
- `ipsw/`、`donors/`、`state/`、`build/` 全部在 `.gitignore` 内，只存在于你自己的机器上；
- 构建时由 `refract.py` 从**你自备的 IPSW** 和**你设备的 DFU 快照**里提取、解密、重签，产物落在 `build/`，不会进入版本库；
- 所以克隆下来是构建不出系统的：需要一台 iPhone 6、macOS 加 Xcode SDK、以及下表列出的 IPSW。固件请从 Apple 官方服务器或 [ipsw.me](https://ipsw.me) 自行下载，链接见下一节。

## 现状

iOS 16.7.16 装在独立的 `System16-1` / `Data16-1` 卷上，与 iOS 12.5.8 共用一个 APFS 容器；s1/s2/s3（系统、数据、基带）未被修改，正常开机仍是 iOS 12。

| 项 | 状态 | 验证方式 |
| --- | --- | --- |
| 开机、显示、GPU | ✅ | 实机进入桌面 |
| 触屏 | ✅ | `AppleMultitouchN1SPI` attach 到 `multi-touch@0`，`IONameMatched=multi-touch,n61`，Sensor Rows 29 |
| USB（lockdown、配对、syslog） | ✅ | 实机 |
| SSH / 越狱（palera1n rootless、Sileo） | ✅ | `uname` 为 16.7.16，194 个进程，`/var/jb` 正常 |
| 激活 | ✅ | 实机 |
| 基带（Mav10） | ✅ | `hsic-baseband@04100000`、`pdp_ip0` 出现；6 处 telephony 补丁逐字节匹配 |
| Wi-Fi 2.4 GHz | ✅ | 已关联 2.4 GHz 热点（channel 8 / 20 MHz） |
| Wi-Fi 5 GHz | ✅ | 实机复测：可扫描并关联 5 GHz 热点 |
| 蓝牙 | ✅ | BCM4350C2 身份字节取自本机 12.5.8 配置表 |
| 充电、电池、震动、音频、NFC、ALS | ✅ | 沿用上游通路，机型值已按 N61 落实 |
| 触摸 / 前后摄像头 | ⚠️ | 补丁已落盘、驱动侧 attach 已验证，功能仍需实机回执 |
| 运动（CLOscar）、Touch ID、iCloud 备份 | ⚠️ | 沿用上游补丁，N61 未单独实机回归 |

## 快速开始

### 1. 准备环境

完整安装流程需要 Xcode 的 iPhoneOS SDK；只做离线宿主构建时，Command Line Tools 即可。项目要求 Python 3.10+。

```sh
git clone --recursive https://github.com/Tusi-Toast/refract-n61.git
cd refract-n61
tools/bootstrap.sh
source .venv/bin/activate
```

已有源码、仅修复工具架构时用 `tools/bootstrap.sh --host-only`。可运行 `python tools/doctor.py --target n61-ios16` 检查宿主环境。使用 sudo 时请显式指定 `.venv/bin/python`，避免退回系统 Python。

`tools/setup.py` 会生成 `donors/` 并从源码构建 gaster；之后缺的 donor 与 IPSW 派生输入由 `refract.py init` 补齐（`all` 会自动先跑）。首次构建需设备处于 DFU，用于解密 iBSS、iBEC。

### 2. 下载 IPSW

按 `ports/n61.py` 的 donor 表下载，文件名保持不变放入 `ipsw/`。仓库不提供这些文件，只提供位置：

| 文件 | 用途 | 下载 |
| --- | --- | --- |
| `iPhone_4.7_12.5.8_16H88_Restore.ipsw` | 本机原版：iBSS/iBEC、SEP、DeviceTree、开机 logo、原生硬件材料 | [iPhone7,2 · 16H88](https://ipsw.me/download/iPhone7,2/16H88/) |
| `AppleTV5,3_16.6_20M73_Restore.ipsw` | J42d 内核（Apple TV HD，同为 A8，tvOS 16.6） | [AppleTV5,3 · 20M73](https://ipsw.me/download/AppleTV5,3/20M73/) |
| `iPhone_4.7_P3_16.7.16_20H392_Restore.ipsw` | D20 用户态（iPhone 8，4.7" 750×1334） | [iPhone10,1 · 20H392](https://ipsw.me/download/iPhone10,1/20H392/) |
| `iPhone_5.5_P3_16.7.16_20H392_Restore.ipsw` | D21 驱动施主（iPhone 8 Plus 的 16 KC） | [iPhone10,2 · 20H392](https://ipsw.me/download/iPhone10,2/20H392/) |
| `iPhone_5.5_15.8.8_19H422_Restore.ipsw` | N66 底料（文件系统节点） | [iPhone8,2 · 19H422](https://ipsw.me/download/iPhone8,2/19H422/) |
| `iPad_64bit_TouchID_15.8.8_19H422_Restore.ipsw` | J96 底料（移植驱动来源） | [iPad5,1 · 19H422](https://ipsw.me/download/iPad5,1/19H422/) |

内核来自 tvOS，是因为 iOS 16 已不再为 A8 发布内核；用户态来自 iPhone 8，是因为它的屏幕规格与 N61 逐像素一致，机型识别与 UI 缩放不需要额外改。

> 链接指向 ipsw.me 上对应设备的对应版本条目，仓库本身不托管任何固件。tvOS 16.6 那条已经不签名（恢复不了），但这里只从里面取内核，能下载就够；其余条目以页面显示的签名状态为准。下载后请核对文件名与 SHA256，避免拿错版本。

### 3. 安装与启动

设备进入 DFU，识别分区后新建并安装：

```sh
.venv/bin/python refract.py slots identify
sudo .venv/bin/python refract.py all --device n61 --system new:16
# 之后每次开机：
.venv/bin/python refract.py boot --device n61 --system 16-1
# 越狱安全模式（本次开机不跑 rc.d、不加载越狱守护进程）：
.venv/bin/python refract.py boot --device n61 --system 16-1 --safe-mode
```

`devices/` 下有多台设备（本仓库同时保留 `n56` 与 `n61`），所以命令要带 `--device n61`。

```mermaid
flowchart LR
  A["DFU"] --> B["解密 iBSS / iBEC"] --> C["SSHRD ramdisk"] --> D["重提 IM4M"]
  D --> E["建 System16 / Data16"] --> F["写 rootfs + 补丁"] --> G["构建六件套"] --> H["bootx 进 iOS 16"]
```

> [!IMPORTANT]
> - 回原机系统：断开数据线正常开机即可（s1 上的 iOS 12 未改动）。
> - `--dry-run` 只打印流程，不访问、不写设备，也不生成产物。
> - 刷机后旧 IM4M 与旧启动包全部失效；单独跑 `build` 前必须先 `extract-im4m`，否则会拿过期 IM4M 签名。
> - 多系统分区、启动和 donor 快照见 [docs/volumes.md](docs/volumes.md)。

### 本地目录

以下目录已加入 Git 忽略规则：

| 目录 | 内容 | 是否入库 |
| --- | --- | --- |
| `ipsw/` | 自行下载的 IPSW；派生输入自动生成到 `ipsw/cache/derived/` | ❌ |
| `donors/` | `tools/setup.py` 生成的固件输入 | ❌ |
| `state/n61/` | 本机状态：IM4M、系统与分区记录、donor 快照（219 个文件 / 约 75 MB）、LLB 备份 | ❌ |
| `build/` | 生成结果，`build/systems/16-1/` 下是六件套与检查点 | ❌ |
| `devices/` `ports/` `patches/` `docs/` | 机型定义、目标注册、补丁与文档 | ✅ |

## 这个端口做了什么

上游只支持 N56。N61 复用同一套框架，机型相关的部分全部重做，改动分五层：

**1. 机型与目标**

- `devices/n61.py`：硬件标识全部取自本机 12.5.8 的 `DeviceTree.n61ap`——`arm-io,t7000`、`pmu,d2186`、`multi-touch,n61`、`audio-control,cs42l67`、`charger,sn2400`；开机 logo 用 `@2x~iphone`（4.7"，N56 是 `@3x`）；Wi-Fi 固件集 `tempranillo`；蓝牙身份字节取自本机 bcm4350 配置表。
- `ports/n61.py`：注册 `ios16` 目标，patch 组为 `n56/shared + n56/ios16 + n61/ios16`，donor 组合为 J42d 内核 / D21 驱动 / D20 用户态 / N66+J96 底料，并用 `kc_impl` 把 `touch_personality` 与 `wlan_4345` 换成 N61 实现。

**2. 设备树**

- `patches/n61/ios16/dt/base.py` 以本机 12.5.8 DT 为基底，文件系统节点取自 N66。
- 上游 `dt_patch.patch_native()` 原本硬编码 `multi-touch,n56` / `multi-touch,j96`，改为按机型生成 compatible，N61 得到 `multi-touch,n61`，触摸驱动才匹配得上。

**3. 内核集合**

- **Wi-Fi**：tvOS 16 的 BCMWLAN 删掉了 BCM4345 分支，PCIe 枚举正常但芯片管理器在 `Unsupported chipNumber: 0x10F9` 处退出。`wlan_4345` 把工厂出口改成先判 `0x10F9`，调用 16 的 `withChip43452`，再把这个配置结构的 10 个表指针改写为 4345 的配置表；hashstore 里 `C-4345__s-B1` 三条摘要换成 N61 原生固件摘要。
- **触控**：`touch_personality` 换成本机 personality，`AppleMultitouchN1SPI` 才能绑定 `multi-touch@0`。
- **机型值**：thermal（类名、产品 `0x43a35`、滤波字）、AVGestalt（`_devices` 换成 N61）、蓝牙、输入按键表。

**4. rootfs 与 dyld cache**

- `n61_model_files.py` 写入机型文件；相机能力表按 N61 路径落盘：`CMCapture.framework/N61`（`AVCaptureSession.plist` 8,879 B、`CameraSetup.plist` 11,189 B）与 `MediaToolbox.framework/N61`（H6ISP 1,553,280 B、HDR 244,304 B、SIS 253,072 B）。
- `b1_firmware.py` 改为按机型选文件集：N61 用 `tempranillo.*`，N56 用 `barbera.*`。
- `dyld_cache.py` 的 `checkpoint_version` 纳入模块集与 `READY_MODELS`，模块增减会触发重签，避免复用旧缓存。
- `telephony.py` 的 `READY_MODELS` 加入 N61，复用 N56 的 `product=0x11 / radio=1 / vendor=1 / DIAG HSIC 0x4100000`：N56、N61、N69 同属一个 radio group、同代 Mav10 基带。实机 6 处补丁逐字节匹配后才确认可用。

**5. 流程健壮性**

- `core/ramdisk.py`：`require_sep()` 不再依赖 `seputil --ping` 的严格退出码；`ready()` 不再把 iOS 16 自带的 OpenSSH 误认成 ramdisk（改用 `/mnt1` 与内存根判据）。
- `REFRACT_NO_BULK=1`：跳过不稳定的 dropbear 大块传输通道，走普通 SSH；rootfs 18 万文件在当前环境下约 32 分钟。
- rootfs 写入遇到 `root:wheel 600` 文件需 `sudo`，且必须与写盘流程在同一条命令里（`sudo` 缓存跨进程不保留）。

## 已知问题

**1. 5 GHz 曾误判为不可用（结论已撤销）**

早期一轮测试的扫描列表里只有 2.4 GHz 热点，据此定位到 `AppleBCMWLAN` 的双频能力位，并写下「扫不到 5G」。后续实机复测，5 GHz 热点可以正常扫描并关联，该结论作废：日志里「Dual band not supported」的清零支路确实存在，但它并不阻断 5 GHz 关联，说明该位不是 5 GHz 可用的前提。下面保留当时的分析，供再次遇到类似现象时参考：

`AppleBCMWLAN` 在 `0xfffffff0060c4fb8` 处读 `ivars+0xb1f` 的 bit `0x20` 判断“是否支持双频”，该位为 0 时把 5G 信道表整段清零，然后打印：

```text
Dual band not supported, so assuming 2.4GHz is the basic and should be supported,
initialize 5GHz channels to zero
```

同一字节另有两处只读引用（选 802.11 能力 IE、能力上报），确认是全局能力位。该位由结构体批量初始化写入（SROM / 板级参数解析、locale manager 初始化），不是单个指令点的结果。实机上 `IO80211Locale = "Unknown"`、`IO80211CountryCode = "CN"`，与“cartridge 没喂进 locale”一致。

现场取证（设备已开机、SSH 可用）：

```sh
log show --last 10m --predicate 'eventMessage CONTAINS "Dual band"' --style compact
log show --last 10m --predicate 'eventMessage CONTAINS "SROM present"' --style compact
ioreg -r -c AppleBCMWLANCore -l -w0 | tr ',' '\n' | grep -iE 'locale|country|chan|band'
```

原先准备的三条修改（用户态下发 locale、内核强制走双频分支、补齐 `P-tempranillo_*` 板级参数）都不需要做了，代码里也没有为此改动。若后续在个别路由器上仍扫不到 5G，先确认热点是否广播 5G SSID、用的是哪个信道（DFS 与 149+ 在部分地区默认不可见），再往上翻上述日志。

**2. 空间**

iPhone 6 有 16 / 32 / 64 GB 三种。16 GB 机型装完 iOS 16 + rootless 越狱后余量很小，安装前先清理 s2；`Data16` 需要放得下 rootfs（约 5 GB 解包后）。建议 64 GB 机型。

**3. 1 GB RAM**

jetsam 表已按 N61 补入，但重载场景（相机 + 后台 + Safari）仍会杀后台，这与原机 iOS 12 的观感接近，不是移植缺陷。

**4. 待回执**

触摸与前后摄像头只做到“补丁落盘 + 驱动 attach 验证”，实际手感与成像需要实机确认后再更新本表。

## 参与开发

欢迎新设备、新系统与修复，请先读 [CONTRIBUTING.md](CONTRIBUTING.md)。代码结构见 [docs/patch-layout.md](docs/patch-layout.md)，上游工具见 [tools/UPSTREAM.md](tools/UPSTREAM.md)。

提交前请：

1. 不要提交任何固件、IPSW、rootfs 或 `build/` 产物；PR 里出现二进制固件会被直接关闭。
2. 补丁改动带上验证方式（`ioreg` 输出、`stat` 尺寸、逐字节比对结果），便于复现。
3. 新增系统（13 / 14 / 15）照 `ports/n61.py` 加目标，机型值优先从本机 12.5.8 的 DT 与固件里取，不要从别机型抄。

## 作者

上游框架、N56 端口与全部移植方法论：**CelestialSayuki（Celestial紗雪）**。

| 平台 | 账号 |
| --- | --- |
| GitHub | [@CelestialSayuki](https://github.com/CelestialSayuki) |
| X | [@CelestialSayuki](https://x.com/CelestialSayuki) |
| Telegram | [@CelestialSayuki](https://t.me/CelestialSayuki) |
| Bilibili | [Celestial紗雪](https://space.bilibili.com/514518697) |
| 邮箱 | [CelestialSayuki@qq.com](mailto:CelestialSayuki@qq.com) |
| 个人主页 | [infodrop.cn](https://infodrop.cn) |

本仓库的 N61 端口由 **Tusi-Toast** 维护（[refract-n61](https://github.com/Tusi-Toast/refract-n61)）。

## 致谢

- [Refract](https://github.com/CelestialSayuki/refract)（原 `n56-patcher`）：框架、流程与 N56 端口，本仓库的全部基础；
- checkra1n / PongoOS：checkm8 与 DFU 侧工具链；
- palera1n：rootless 越狱；
- SSHRD_Script：ramdisk 构建。

## 支持项目

如果这个项目帮到了你，欢迎[打赏支持上游](https://github.com/CelestialSayuki/refract/blob/master/DONATE.md) 🥺

## 许可证

本项目以 [GPL-3.0](LICENSE) 授权。`tools/checkra1n-kpf/` 保留上游 PongoOS 的 MIT 协议，submodule 遵循各自上游协议。

**仓库不包含 Apple 固件**：IPSW、系统镜像、驱动与固件包均不在本协议授权范围内，也不随仓库分发；如需要，请自行从 Apple 获取。
