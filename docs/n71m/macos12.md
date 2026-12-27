# N71m · macOS 12.6

iPhone 6s（N71mAP / A9）上的 macOS 12.6（21G115），装在原机 iOS 15.8.8（s1–s7）之外的独立 APFS 单卷上，原机系统保留可启动。内核与启动链来自 iOS 15.8.8（19H422），用户态为 macOS 12.6 原版，arm64e 改写为 A9 可运行的 arm64。

| 项目 | 规格 |
| --- | --- |
| SoC | Apple A9 `s8003`（Twister 双核，arm64，无 PAC / LSE / SHA-512） |
| 内存 | 2 GB LPDDR4 |
| 显示 | `adbe0,s8000` / `lcd,pinot`，750×1334 @ 60 Hz |
| GPU | `gpu,s8003`（`AGXAcceleratorG5P_C0` / `AGXMetalA9`） |
| PMU | d2255 |
| 触摸芯片 | `multi-touch,n71`（固件 `C1F5B,1`） |
| codec / 充电 IC | cs42l71 / sn2400 |
| 存储布局 | 原机占用 s1–s7；macOS 12 安装在独立单卷（`single_volume=True`、`volume_group=False`、`data_protection="none"`） |

## 可用

| 功能 | 说明 |
| --- | --- |
| 启动与桌面 | DFU 引导进入 Setup Assistant，完成管理员账户创建并进入 macOS 12.6 桌面 |
| 显示与横屏 | WindowServer 正常合成；`refract-rotate` 以 LaunchAgent（`Aqua` / `LoginWindow`）运行，带 WindowServer 启动重试并保持 90° 横屏 |
| 图形与 Metal | `AGXMetalA9` 与相关用户态增量包通过 `macos_extras` 写入 boot TrustCache |
| 触摸输入 | 多点触控驱动加载并翻译为指针输入 |
| 芯片信息 | `dt.soc_identity` 写入 `Apple A9`、双核与 `LPDDR4` 标识，`sysctl machdep.cpu.brand_string` 与“关于本机”正确显示 `Apple A9` |
| Wi-Fi | `kc.wlan_ioctl_open` 与 `kc.wlan_scan` 移植自 `t7001`，实机 Wi-Fi 已完全可用 |
| SEP 阻塞规避 | `kc.aks_no_sep_wait` 跳过 AKS / AMFI / ACM 的 SEP 端点阻塞等待，避免进程在 `Us` 状态永久挂起 |
| 指令模拟 | 开启 `lse_sha512`，由内核陷入模拟 A9 缺失的 LSE、SHA-512/SHA-3 与 PAC 相关指令 |

## 不可用与已知限制

| 项目 | 现状 |
| --- | --- |
| APFS 卷组与 FileVault | 设备端无法建立第二套 System/Data 卷组（`0xC001`），且 ramdisk 中加载 SEP 会导致挂死，因此采用单卷未加密模式（`data_protection="none"`），不支持 FileVault。 |
| SEP 与 Touch ID | 当前启动链尚未拉起 SEP（`sep-booted` 未置位），`biometrickitd` 无法连接 Mesa 端点，Touch ID 暂不可用。 |
| 睡眠唤醒 | 未启动 SEP 时，系统进入空闲休眠后 `AppleSEPManager` 等待 SEP power-gate 超时 5 秒并在诊断路径解引用空指针触发 panic 重启回 iOS；建议进入桌面后执行 `sudo pmset -a sleep 0 displaysleep 0 disksleep 0` 关闭自动休眠。 |
| 首次建号卡顿 | Setup Assistant 创建账户时，若系统节流的 `com.apple.metadata.mds` 导致 `writeconfig` 阻塞在 `_MDUserListChange`，需先执行 `launchctl bootout system/com.apple.metadata.mds` 解除阻塞。 |
| 其余外设 | 蓝牙、音频、相机尚未验证。 |

## 构建

```sh
python3 refract.py --device n71m build --system macos12-1
python3 refract.py --device n71m boot --system macos12-1
```

补丁组按 `ports/n71m.py` 的 `patch_groups`：`shared`、`system/macos12`、`device/n71m/macos12`。

需要的 IPSW 放在 `ipsw/`：

```text
ipsw/iPhone_4.7_15.8.8_19H422_Restore.ipsw   # 提供内核、DT、启动链与固件
ipsw/UniversalMac_12.6_21G115_Restore.ipsw   # macOS 12.6 用户态
```

A9 / iOS 15 没有 `IOLLBFirmwareDevice`（`supports_llb=False`），IM4M 直接从 `apticket.der` 提取（`im4m_source="apticket"`）。

## 补丁要点

内核（`patches/device/n71m/macos12/kc/`）：

- `kc.aks_no_sep_wait`：修补 AKS / AMFI、`AppleSEPCredentialManager::getSEPEndpoint` 以及 `AppleSEPManager` 休眠 5 秒超时 panic，避免无 SEP 时阻塞或空闲休眠崩溃。
- `kc.swap_files` / `kc.swap_first`：移植自 `t7001`，将交换文件上限由 5 抬至 32（640 MB → 4 GB），内存紧张时优先换出而非立即触发 jetsam 杀进程。
- `kc.vm_max_address`：移植自 `t7001`，将 64 位用户态虚拟地址空间上限由 63 GB（默认按 2 GB 内存缩至 11.4 GB）抬至 256 GB，并将 GPU Carveout 保留区由 384 GB 缩至 16 GB，以便 JavaScriptCore Gigacage 等大块保留映射可直接分配。
- `kc.audio_private` / `kc.audio_controls`：隐藏 Voice/BT 附属音频通路；将 `CS35L19` 扬声器标为 `is private` 交由 `MacAudio.driver` 做数字音量；修正 `CS42L71` 耳机音量范围（`-50..0 dB`）与插拔自动切换；给 `AppleM68Buttons` 补充 Consumer Control（`0x0C/1`）以启用实体音量键。
- `kc.wlan_ioctl_open` / `kc.wlan_scan`：放行 `IO80211Family` ioctl 打开权限并修复 AWDL 与扫描 `EIO` 返回，使 `en0` 正常上电。
- `kc.hw_model_identifier` / `kc.amfi_map_jit` / `kc.kext_collection_type` / `kc.securetoken` / `kc.sandbox_macos`：适配 macOS 用户态的机型标识、JIT、kext 集合类型、软件 SecureToken 与沙盒策略。
- `kc.apfs_*` / `kc.root_rw` / `kc.mount_policy` / `kc.firmlinks`：适配单卷根文件系统挂载与可写根卷。

设备树与用户态（`patches/device/n71m/macos12/dt/`、`impl/rootfs/`、`rootfs/`）：

- `dt.base` / `dt.soc_identity` / `dt.bluetooth`：基于原机 `DeviceTree.n71map` 重建设备树，并注入 `Apple A9`、核心数与 `LPDDR4` 属性。
- `rootfs.speaker_dsp`：为 `MacAudio.driver` 生成 iPhone 6s 单扬声器（`1Ch`）DSP 调音配置（去 `hwch` 匹配限制、200 Hz 高通、`-12 dB` 安全衰减、初始音量 `-20 dB`）。
- `impl/rootfs/rotate.c`：横屏旋转代理（`refract-rotate`），通过 LaunchAgent 启动，带 WindowServer 就绪重试且退出时不强制恢复竖屏。
- `macos_extras`（`display_extras`、`dsc_metal_extras`、`featureprofile_extras`、`compiler_redirect_extras`）：将 `AGXMetalA9` 与 Metal 编译器重定向相关二进制的 cdhash 写入 boot TrustCache。
