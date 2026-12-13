# N61（iPhone 6）文档

iPhone 6：A8（t7000）、1 GB RAM、4.7" 750×1334、PMU d2186、触摸芯片 `multi-touch,n61`、Wi-Fi BCM4345（`tempranillo`）、基带 Mav10、充电 IC SN2400、codec CS42L67。原机系统 iOS 12.5.8（16H88）。

## 目标

| 系统 | 状态 | 文档 |
| --- | --- | --- |
| iOS 16.7.16（20H392） | 可用（含 5 GHz Wi-Fi），作者实机验证 | [16.md](16.md) |
| iOS 15.8.8（19H422） | 已接入补丁链，未构建、未上机 | 见下 |
| iOS 14.8（18H17） | 已接入补丁链，未构建、未上机 | 见下 |
| iOS 13.7（17H35） | 已接入补丁链，未构建、未上机 | 见下 |

本仓库没有 iPhone 6，也没有 N61 / N71 的 IPSW，N61 的 KC/DT/rootfs 只做过静态与补丁清单检查；上机结论都来自 PR #25 作者的设备。

## 代码结构

- `ports/n61.py` 的 `patch_groups`：`shared`、`device/t7000`、`device/t7000/<系统>`、`device/n61`（16 另加 `device/n61/ios16`）。`device/t7000` 是 A8 通用组，N56 与 N61 共用；`device/n61` 只放 N61 自己的东西（机型文件、DT 基底、构建输入）。
- 机型数值集中在 `patches/device/t7000/models/n61.py`：Wi-Fi 前缀与摘要、触摸合并值、CommCenter 产品表、热管理、运动偏移、原机内核摘要、16 的 telephony / motion 就绪标志。补丁里没有机型分支，缺哪一项会直接报错。
- 原机材料（DT、内核、固件）取自本机 12.5.8（16H88）IPSW，其余施主见各系统一节。同名补丁 id 以后加载的组为准。

## 各系统

### iOS 16.7.16

[16.md](16.md)。
- **可用**：开机、显示、GPU、触屏、前后摄像头、USB、激活、越狱、基带通话、Wi-Fi 2.4/5 GHz、蓝牙、充电、音频、震动、NFC、ALS。
- **不可用**：运动传感器。`MOTION_16_READY` 为 False，dyld cache 阶段会跳过并告警，不套用 N56 的值；要补需从 N61 固件取 provider/caps 表项与硬件枚举。
- **未回归**：Touch ID、iCloud 备份（N56 的补丁，N61 没单独测）。
- **沿用 N56 的值**：`telephony` 的 DIAG HSIC 位置（只影响 USB 诊断）；相机能力位按 N56 写，iPhone 6 无 OIS，需按 N61 原生表核。

### iOS 15.8.8

复用 N56 的 15 补丁组。iPhone 施主 rootfs 一律取 4.7" 的 N71（`rootfs_alias`：补丁里的 `n66` 角色换成 `n71`），内核与设备树底料仍取 N66。机型差异来自 `models/n61.py` 与设备清单：Wi-Fi 摘要与 hashstore 克隆、触控、蓝牙身份、相机条目名、基带板名、热管理、运动表项。
- 未核实：运动表项（相邻 +4）、`audio_final` 的 N61 原生内核摘要（来自 PR 作者的 fork）；构建时 before 字节或摘要不符会直接报错。
- N71 的 15.8.8 IPSW 与 `n71ap` 设备类是按文件名和 build 推的。N66 的 `SystemImageID` 校验已去掉，版本与 build 校验保留。

### iOS 14.8 / 13.7

复用 N56 同版本补丁。UI 资源取 N71（`ui_resource_profile`，iPhone 6 与 6s 同为 4.7" @2x），缺的资源回退 N66。
- Wi-Fi：13 的内核按 `barbera` 名查固件，N61 板上是 `tempranillo`，所以 hashstore 键保持 `barbera`、字节取原机，部署时另存一份 `barbera` 名（`b1_alias_barbera`）。14 的 hashstore 直接用原机字节。
- 基带：13 的 CommCenter 产品表把 N61（product `0x1a`）指到 Mav10 分支；14 的产品指令与机型无关。
- 仍是 N56 的值，没有按 N61 取证：13 / 14 的 thermal、13 的蓝牙身份。
- 选择来自 tlfares 的 fork 标签（`archive/ios13`、`ios14-old-layout`），未核实。

## 加一个新系统

1. 在 `ports/n61.py` 的 `PORTS` 里加一条：`patch_groups` 带上 `shared`、`device/t7000`、`device/t7000/<系统>`、`device/n61`（跨系统共用的机型文件）与 `device/n61/<系统>`，`source_profiles` 指定 donor 与 build。
2. 在 `patches/device/n61/<系统>/` 下建 `inputs.py`（派生输入）、`dt/base.py`（DT 基底）、`rootfs/`、`impl/kc/`。
3. 机型值从本机 12.5.8 里取并写进 `patches/device/t7000/models/<机型>.py`（同 SoC；不同 SoC 另建 `device/<SoC>` 组）：`DeviceTree.n61ap`、`C-4345__s-B1/tempranillo.*`、bcm4350 配置表。
4. 任何会改变模块集或 `READY_MODELS` 的改动，都要让 `checkpoint_version` 跟着变，否则会复用旧 dyld cache。
5. 实机验证通过后再更新本表与 `16.md` 的状态列。

## 注意

- 本目录只写结论与方法，不放固件、不放 IPSW、不放构建产物。
- 设备相关数值（偏移、文件名、尺寸）请以实机或 `ioreg` / `stat` 输出为准，写进文档时附上取证方式。
