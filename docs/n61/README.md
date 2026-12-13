# N61（iPhone 6）文档

iPhone 6：A8（t7000）、1 GB RAM、4.7" 750×1334、PMU d2186、触摸芯片 `multi-touch,n61`、Wi-Fi BCM4345（`tempranillo`）、基带 Mav10、充电 IC SN2400、codec CS42L67。原机系统 iOS 12.5.8（16H88）。

## 目标

| 系统 | 状态 | 文档 |
| --- | --- | --- |
| iOS 16.7.16（20H392） | 可用（含 5 GHz Wi-Fi） | [16.md](16.md) |
| iOS 15.8.8 | 未移植 | — |
| iOS 14.8 | 未移植 | — |
| iOS 13.7 | 未移植 | — |

13 / 14 / 15 已有 N56 版本，N61 尚未适配。原因是这三版同样需要机型化：触摸 personality、相机能力表路径、thermal 类名与产品号、AVGestalt `_devices`、Wi-Fi 固件集（`tempranillo` 而不是 `barbera`）、蓝牙身份字节。搬运时不要照抄 N56 的产物，按本机 12.5.8 的 DT 与固件重新取值。

## 现状

2026-12 并入主线（PR #25，按分层重排）。结论：**iOS 16.7.16 主要功能可用，其余系统未适配，三项功能待补。**

- **代码结构**：`ports/n61.py` 的 `patch_groups` 是 `shared`、`device/n56`、`device/n56/ios16`、`device/n61/ios16`。N56 的补丁已按机型参数化（默认值不变，N56 ios16 的 KC/DT 构建与并入前逐字节一致），N61 只在 `patches/device/n61/ios16` 里放自己的差异：DT 基底、触摸 personality、Wi-Fi 4345 固件摘要、机型文件、构建输入。同名补丁 id 由后加载的 n61 组覆盖。
- **可用（作者实机）**：开机、显示、GPU、触屏、前后摄像头、USB、激活、越狱、基带通话、Wi-Fi 2.4/5 GHz、蓝牙、充电、音频、震动、NFC、ALS。
- **不可用**：运动传感器。`motion` 的 `READY_MODELS` 只含 N56，N61 构建时 dyld cache 阶段会跳过并告警（不套用 N56 的值）；要补需从 N61 自己的固件取 provider/caps 表项与硬件枚举。
- **未回归**：Touch ID、iCloud 备份（N56 的补丁，N61 没单独测）。
- **沿用 N56 的值**：`telephony` 的 DIAG HSIC 位置（只影响 USB 诊断，不影响激活与通话）；相机能力位按 N56 写，iPhone 6 无 OIS，需按 N61 原生表核。
- **未移植的系统**：13 / 14 / 15（见上表）。
- **验证范围**：本仓库没有 iPhone 6，N61 的 KC/DT/rootfs 在合并时只做了静态与列表检查；上机结论来自 PR 作者的设备。

## 加一个新系统

1. 在 `ports/n61.py` 的 `PORTS` 里加一条：`patch_groups` 带上 `shared`、`device/n56`、`device/n56/<系统>` 与 `device/n61/<系统>`，`source_profiles` 指定 donor 与 build。
2. 在 `patches/device/n61/<系统>/` 下建 `inputs.py`（派生输入）、`dt/base.py`（DT 基底）、`rootfs/`、`impl/kc/`。
3. 机型值从本机 12.5.8 里取：`DeviceTree.n61ap`、`C-4345__s-B1/tempranillo.*`、bcm4350 配置表。
4. 任何会改变模块集或 `READY_MODELS` 的改动，都要让 `checkpoint_version` 跟着变，否则会复用旧 dyld cache。
5. 实机验证通过后再更新本表与 `16.md` 的状态列。

## 注意

- 本目录只写结论与方法，不放固件、不放 IPSW、不放构建产物。
- 设备相关数值（偏移、文件名、尺寸）请以实机或 `ioreg` / `stat` 输出为准，写进文档时附上取证方式。
