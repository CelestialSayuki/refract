# iPhone 6 Plus（iPhone7,1 / n56ap）运行 iOS 16.7.16 的实测报告

> 测试时间：2026-12-17 至 2026-12-18  
> 报告日期：2026-12-20  
> 目标：Refract `n56-ios16` / iOS 16.7.16（20H392）  
> 测试设备：iPhone 6 Plus（iPhone7,1 / n56ap，A8/T7000，16 GB），原系统 iOS 12.5.8（16H88）  
> 结果摘要：**安装成功、首次启动与激活成功；首次设置后重复启动失败；设备最终退役。**  
> 隐私说明：公开版省略了 ECID、UDID、序列号、主机用户名和本机路径。需要排障时可在私下提供完整日志。

**English abstract:** A 16 GB iPhone 6 Plus was installed with iOS 16.7.16 (20H392) via Refract `n56-ios16` and reached normal mode, setup and activation. After setup, repeated boots stopped during early kernel initialization; later restore attempts failed and the unit was retired. This report documents the verified first-boot result, tools, manual and AI-assisted host setup, solved/unresolved issues, and the limits of old-device experiments. Device identifiers are omitted.

## 目的

这份报告的目的不是宣称“iPhone 6 Plus 可以当作 iOS 16 日常机”，而是向 Refract 上游和社区提供一份可复核的边界记录：

- 记录一台 16 GB iPhone 6 Plus 上，实际走通的工具链、主机配置与安装/启动流程；
- 明确区分“首次启动成功”和“可以重复、可靠地启动”；
- 说清楚哪些问题已解决、哪些仍未解决，以及最后这台设备发生了什么；
- 给想拿老设备做实验的人一个可复用的检查清单，避免把“一次成功”误当成“可持续使用”；
- 如果这份记录对上游文档、测试验收或后续修复有帮助，欢迎维护者取舍和改写。

本报告只描述一台设备、短时间内的一次实测，不能替代上游的完整验收，也不构成对任何设备或数据的保证。

## 0. 结果摘要

- 2026-12-17：在一台 16 GB iPhone 6 Plus 上，通过 Refract 将 iOS 16.7.16（20H392）安装到独立的 `System16` / `Data16` 卷（s4/s5），完成首次设置、激活，并被 Windows 主机识别；i4Tools 读取到 `ProductVersion=16.7.16`、`BuildVersion=20H392`、`ActivationState=Activated`。
- 同日确认系统组合为：**tvOS 16.6（20M73）的 A8 内核 + iPhone 8 Plus 16.7.16 用户态**，rootless palera1n，Data 加密。
- 首次启动后，16 GB 设备的内部存储只剩约 **2.57 GB**。
- 2026-12-18：首次设置后尝试再次启动，多次卡在**早期内核初始化**阶段，无法再次进入正常模式。此后尝试恢复原系统 iOS 12.5.8，也未能成功，设备最终退役。
- 这台设备在最后阶段仍能通过 BootROM DFU、pwn、iBSS、iBEC，但任何内核都未能完成启动；最后一张屏幕日志停在内核早期驱动。根因尚未定位，供电/电池/硬件状态是主要嫌疑之一。

## 1. 测试设备与材料

### 1.1 设备

| 项目 | 内容 |
| --- | --- |
| 型号 | iPhone 6 Plus |
| 设备标识 | `iPhone7,1` / `n56ap` |
| SoC | Apple A8（T7000） |
| 存储 | 16 GB |
| 原系统 | iOS 12.5.8（16H88） |
| 目标系统 | iOS 16.7.16（20H392） |
| 内核 | tvOS 16.6（20M73）Apple TV HD（J42d，同 A8）内核 |
| 用户态 | iPhone 8 Plus（D21）16.7.16 |
| 安装位置 | 独立 `System16` / `Data16` 卷，安装后为 s4/s5 |
| 越狱 | palera1n rootless；Data 加密 |
| LLB | 测试期间写为 logo，开机默认进入 DFU（每次启动需主机引导） |
| 唯一标识 | 公开版省略；排障时可私下提供 ECID / UDID / 序列号 |

### 1.2 五份 IPSW 材料

本机测试使用的材料共 5 份（约 23.5 GB）：

| 用途 | 文件名 |
| --- | --- |
| N56 原机系统 / 基础与原生材料 | `iPhone_5.5_12.5.8_16H88_Restore.ipsw` |
| iOS 15.8.8 的 N66 材料（设备树、驱动移植底料） | `iPhone_5.5_15.8.8_19H422_Restore.ipsw` |
| iOS 15.8.8 的 J96 材料（同上） | `iPad_64bit_TouchID_15.8.8_19H422_Restore.ipsw` |
| tvOS 16.6 J42d 内核 | `AppleTV5,3_16.6_20M73_Restore.ipsw` |
| iOS 16.7.16 D21 用户态 | `iPhone_5.5_P3_16.7.16_20H392_Restore.ipsw` |

## 2. 所需工具

### 2.1 上游项目与主机基础

- **Refract 仓库**（含子模块、`tools/setup.py`、`tools/doctor.py`、`refract.py` 与 `patches/n56/`）。
- **推荐主机**：有真实 USB 的 **macOS**（Xcode Command Line Tools）或 **原生 Linux**（Ubuntu 24.04）。
- Python 3 + `venv` + `requirements.txt`。
- 原生 Linux 拟用依赖（来自本项目交接文档）：
  `python3-venv python3-pip git curl clang lld build-essential libssl-dev pkg-config zlib1g-dev libusb-1.0-0 libfuse3-dev fuse3 unzip zip xz-utils file kmod usbutils p7zip-full strace`。
- 设备侧：带 Lightning 数据线；处于 DFU / Recovery 时能被主机识别。

### 2.2 无 Mac 的 Linux / WSL 环境额外需要的构建适配

本次主机只有 Windows，没有真实 macOS。为了让 Refract 的 Linux 构建路径能工作，实际补齐/修改过以下内容。它们不是上游清单里的必备项，但对我这台机器是必需的：

| 环节 | 本次遇到的缺口 | 处理 |
| --- | --- | --- |
| APFS 挂载 | Linux 上是 FUSE，脚本只按 macOS 预期读取类型/路径 | 让 `core/dmg.py` 识别 FUSE，并复用已有挂载；路径指向 `root/` |
| iPhoneOS SDK / xcrun | 没有 Xcode；Theos SDK 缺 IOKit；裸 `clang -arch` 不会切到 iPhoneOS | 补完整 iPhoneOS 16.5 SDK；补 IOKit TBD/头文件；写 Linux `xcrun` shim，传给 `clang` 正确的 `arm64-apple-ios` 与 lld |
| codesign | ldid 包装器缺 identifier、未签名输入失败、缺 4K 页处理 | 扩展 shim：identifier、entitlements/DER、detached 签名、4K 页（camera 的 H6ISP 会检查页大小） |
| KPF | `palera1n-kpf` 只有 macOS 构建；Linux 下先编不过、后出现未定义符号/多重定义 | 做 Mach-O 到 ELF 的符号映射（外部 `_name` → ELF `name`，局部标签保持局部）；用 `-ffunction-sections -fdata-sections -Wl,--gc-sections` 替代 macOS 的 `-dead_strip` |
| tweaks / ellekit | systemhook 使用裸 clang；缺 `install_name_tool`；binpack 需要 macOS `hdiutil` | 用 xcrun；用 LLVM `install-name-tool` 包装器；binpack 用 7z 解 HFSX，并恢复 7z 拒绝创建的相对符号链接 |
| Sileo 安装 | 安装器检查 app bundle；Linux 只能逐 Mach-O 文件做 ad-hoc 签名，不能重建 `_CodeSignature/CodeResources` | 安装流程改为逐文件签名、跳过 bundle verify；**完整 bundle seal 仍未解决** |
| 断点续跑 | 在 kernelcache、Sileo、tweaks 处中断；中断后重跑 `slots install` 会清空 s4/s5 | 使用 `patch-rootfs` 的检查点续跑；不重复执行破坏性的 `slots install` |

### 2.3 设备启动、越狱与验证组件

- `tools/SSHRD_Script`：生成 SSH ramdisk（本机用了 `./sshrd.sh 12.5.8`）。
- palera1n rootless bootstrap；Sileo、OpenSSH、ellekit、systemhook（由项目/越狱上游提供）。
- 验证/排障：libirecovery/`irecovery`、libimobiledevice/`ideviceinfo`、`idevicerestore`（可选）、Apple Mobile Device Service（AMDS）。
- 本次在 Windows 上：i4Tools/AMDS 用于读取设备版本信息和确认激活，不是 Refract 的构建依赖。

**checkm8 的关键限制（本机实测）**：

- checkm8 的 SETUP 阶段对 USB 时序极敏感。本机试过的 **USB/IP（usbipd-win + WSL2）、VirtualBox、VMware** 均无法让 SETUP 稳定通过；
- 最终用于启动的 checkm8 是 **原生 Windows** 上的 gaster/openra1n，而不是虚拟机内；
- 所以如果需要 pwn，请准备真正的 Mac 或原生 Linux 主机（或原生 Windows 的可用方案）；不要把“虚拟机 USB 直通”当成等价环境。

### 2.4 本次 Windows 原生启动链用到的额外工具

这是一条实测可行但不适合当作上游首选支持路径的方案：

- Windows 原生 gaster（或 openra1n）；
- usbipd-win：仅用于在触发后做一次“不带掉电”的重新枚举，让设备以 `PWND` / WinUSB 出现；
- WDI/libusbK 驱动与 `irecovery`；
- `dfu-clear-reset` 辅助工具（本次自建）；
- iOS 16 启动镜像：iBSS、iBEC、logo、DeviceTree、TrustCache、KernelCache。

复现时请优先使用上游支持的 Mac / 原生 Linux 路径；Windows 原生方案需要反复处理驱动、服务和 USB 状态，可靠性明显较低。

## 3. 手动配置流程

### 3.1 选择主机

按推荐程度：

1. **macOS**（最省事）：安装 Xcode Command Line Tools；真实 USB 直连设备。
2. **原生 Linux**（Ubuntu 24.04）：真实 USB；checkm8 才能正常完成。
3. **Windows + WSL2**：适合构建与安装的大部分流程，但 checkm8/boot 不能依赖 WSL 或 VM 的 USB，需要原生 Windows 的额外工具链。本次采用的就是第 3 种组合。
4. **U 盘启动 Ubuntu Live**：理论上是“不装双系统但获得真实 Linux USB”的选项；本次最终成功路径没有走它，不能算已验证。

### 3.2 基础环境与仓库

macOS：

```sh
xcode-select --install
git clone <refract-repo> refract
cd refract
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
.venv/bin/python tools/setup.py
.venv/bin/python tools/doctor.py --target n56-ios16
```

原生 Linux 还要先安装依赖（见 2.1），并处理 `apple-mfi-fastcharge` 抢占 USB 的问题：

```sh
sudo modprobe -r apple-mfi-fastcharge 2>/dev/null
echo 'blacklist apple-mfi-fastcharge' | sudo tee /etc/modprobe.d/blacklist-apple-mfi.conf
```

本次在 Windows 11 + WSL2（Ubuntu 24.04）里构建，另做了 2.2 的 Linux 适配。没有 Mac 的读者若要复现，需要准备等价的环境与补丁，或者使用一台真实的 Mac/Linux。

### 3.3 准备 IPSW、SSH ramdisk 和越狱上游包

把 1.2 中的 5 个 IPSW 放入 `ipsw/`。首次在 DFU 下生成 SSH ramdisk（需要网络）：

```sh
cd tools/SSHRD_Script
./sshrd.sh 12.5.8
cd ../..
```

下载 iOS 15/16 共用的 rootless 越狱上游包一次：

```sh
python3 -m patches.n56.ios15.impl.rootfs.rootless_bootstrap
```

### 3.4 动 s1 之前：备份、LLB 和回退

这一步非常重要：

- **备份手机数据**。安装会改动分区；本次 16 GB 设备为了腾出 s4/s5 的空间，最终把原 s1 的 iOS 12 格式化了。
- **先保存原版 LLB 备份**。为了每次开机默认进入 DFU，测试期间把 LLB 位置写成了 logo；原版 LLB 的备份与恢复方式是回退的关键。以下 `llb` 操作依赖 SSH ramdisk（即在设备已进入 SSH ramdisk 时、在项目根目录运行）：
  ```sh
  PATH=$PWD/tools:$PATH .venv/bin/python refract.py llb status
  PATH=$PWD/tools:$PATH .venv/bin/python refract.py llb dfu
  PATH=$PWD/tools:$PATH .venv/bin/python refract.py llb restore
  ```
- 如果你还需要原系统可启动，**不要在 16 GB 设备上直接格式化 s1**。本次测试的教训是：原 s1 一旦清掉，后续的恢复尝试又失败，就没有本机回退系统了。donor 快照是资料遗物，不是可启动系统。

### 3.5 安装到独立卷 s4/s5

让设备进入 DFU，然后：

```sh
sudo .venv/bin/python refract.py slots --target n56-ios16 identify
sudo .venv/bin/python refract.py all --system new:16
```

预期行为：

- 新建 `System16` / `Data16`（本机为 s4/s5）；
- Data 默认加密；
- 越狱默认 rootless；
- 安装流程会调用多个阶段：ramdisk、extract-im4m、install、build、boot 等。

如果中途在 kernelcache、Sileo 或 tweaks 处中断：

- 优先走 `patch-rootfs` 的断点续跑；
- **不要**在 s4/s5 已有内容时重跑 `slots install`，它可能清空已写内容；
- 必要时用 `slots rebuild 16-1` 或分步 `build` 重建启动包；
- 只有确认整条安装完成后，才把这次安装视为成功。

### 3.6 LLB 与启动

本次为了后续有线重引导，LLB 位置为 logo，因此每次开机都会进入 DFU。启动命令（上游路径）为：

```sh
.venv/bin/python refract.py boot --system 16-1
```

这条链路依赖主机端 checkm8 和完整启动镜像。不要把它理解成“可以脱离电脑启动”。

### 3.7 本次实际使用的 Windows 原生启动链

这是第一次启动成功的实际路径；操作麻烦，且结果对时序非常敏感：

1. 让设备进入 DFU，`irecovery -q` 应看到 `IBFL:1C`（BootROM DFU）。
2. 在原生 Windows 上运行 gaster（或 openra1n）。gaster 会打印 RESET / SETUP / SPRAY / PATCH；**stdout 的 `ret: true` 不等于设备已经是可用的 PWND 状态**。
3. 本次多次遇到：PATCH 全部 `ret: true`，但设备仍然以普通 libusbK DFU 出现。需要用 usbipd 做一次不带掉电的重新枚举，直到设备以 `PWND:[GASTER]`、service=WINUSB 出现。
4. 关闭 Apple Mobile Device Service 和 i4Tools 服务（避免占用/干扰），再发送自定义 iBSS；设备应变为 `IBFL:1D`。
5. 发送 iBEC，设备进入 Recovery（PID 1281）。
6. 依次发送 logo、DeviceTree、TrustCache、KernelCache，再发 `bootx`。
7. 设备应离开 Recovery，以正常 iPhone 模式（PID 12A8）出现；此时恢复正常模式验证。

本次曾遇到的一个细节：PWND 已出现时，iBSS 上传仍可能报 `Unexpected state 8`；关闭/重启/停止 Apple 服务、改变 USB 重新枚举状态后重试才通过。这说明不能只依赖单一工具的输出，需要同时检查 PnP/InstanceId、`irecovery -q` 的 `PWND`/`IBFL`/`MODE`，以及实际能否进入 normal 模式。

### 3.8 首次开机与验证

- 在 iOS 16 首次设置中完成基础设置，并在主机上点“信任此电脑”。
- Windows i4Tools/AMDS 读取到：
  - `ProductVersion=16.7.16`
  - `BuildVersion=20H392`
  - `ProductType=iPhone7,1`
  - `ActivationState=Activated`
  - 运行时版本已确认。
- 本机完成首次启动后，内部存储约为 **14.9 GB，可用约 2.57 GB**。
- WSL 上 `ideviceinfo` 在未配对时会返回 `Invalid HostID (-21)`；完成首次设置并信任 Windows 主机后，Windows 侧 i4Tools 可读，但这不等于 WSL 主机也已配对。

### 3.9 安装后恢复/回退的教训

后续尝试恢复原系统 iOS 12.5.8 时：

- Windows 上 i4Tools 以完整 Erase 模式恢复，两次都完成了 Recovery Restore Phase，但设备随后没有进入 RestoreOS，约 10 分钟后报 4045；
- WSL 下运行的 idevicerestore 曾成功发送 iBSS，但 USB/IP 观察不到设备重枚举，工具中止；
- 最后用 SSHRD ramdisk 引导，内核日志显示已启动到 KeyStore/AGX 等早期驱动，之后停在 `AppleDieTempController::cpuPerfControllerArrivelHandler: boot_dVF_Factor 0x00010000`，USB 未再枚举。

因此，对这台设备而言，**“先格式化 s1、以后再恢复原系统”不是一个可靠的回退方案**。这一点必须在安装前讲清楚。

## 4. AI 辅助配置流程

### 4.1 定位

“AI 配置”不是另一种解锁方法；它是由一个能执行命令、读写文件、观察 Windows 桌面和 USB 状态的 AI agent，来承担主机侧的安装、构建、补丁、轮询与日志分析。设备侧的物理动作（DFU 按键、首次设置、信任电脑、观察屏幕）仍由人完成。

本次使用的是 **DeepSeek Harness**（Windows 桌面 + PowerShell + WSL 终端 + 文件工具）。等价的可执行命令与设备访问能力的 agent 也可以做同样的事。AI 的价值在于反复迭代主机侧的 macOS-only 依赖、试错 USB 状态和整理日志；它不能替代维护者的代码审查，也不能替代硬件检查。

### 4.2 需要给 AI 的输入

- 设备信息：型号、SoC、存储、原系统、目标系统、ECID（私有沟通中提供，不要写进公开 PR）和当前状态（DFU / Recovery / 正常）。
- 主机信息：Windows/Linux/macOS 版本、是否 WSL、有没有真实 USB、是否已有 VM、是否装过 i4Tools/Apple 服务、是否有一份可用的原系统备份。
- 仓库路径、IPSW 路径、是否有原版 LLB 备份。
- 明确边界：哪些操作需要人类确认（格式化 s1、写 LLB、清空数据、擦除恢复），哪些日志必须保存，哪些目录可以修改。
- 目标验收：至少完成“安装 + 首次启动 + 版本/激活验证”，并明确记录重启稳定性。不要把“工具打印成功”当作验收。

### 4.3 工作流

1. **环境审计**：AI 读取 `docs/n56/README.md` 和 `16.md`，运行 `tools/doctor.py --target n56-ios16`，列出缺失组件和所有 macOS-only 调用（`xcrun`、`codesign`、`install_name_tool`、`hdiutil`、`nm` 等）。
2. **补齐构建适配**：AI 在 WSL/Linux 里补 SDK、IOKit TBD/头文件、xcrun 与 codesign shim，逐项修复 APFS FUSE、KPF 符号映射、tweaks、binpack、Sileo 安装等。每一个修改都要保存日志和可复查的 diff。
3. **准备材料**：检查 5 个 IPSW 的文件名、路径、可用空间与校验值；生成 SSHRD ramdisk；准备 rootless bootstrap。
4. **危险操作前的人工确认**：在格式化 s1、写 LLB、清空数据、执行 Erase 恢复前，停下来请人类确认；记录备份和回退方式。
5. **安装与续跑**：在 DFU 下执行 `slots identify` 和 `all --system new:16`；AI 负责盯日志；如果中断，使用 `patch-rootfs` 断点续跑，不重跑会清分区的 `slots install`。
6. **启动链排障**：AI 可以读 PnP/InstanceId、`irecovery -q`、USB 服务状态和日志，判断是 PWND、iBSS、Recovery 还是正常模式；它需要反复尝试驱动、服务开关和重新枚举，但物理 DFU 和屏幕观察必须由人完成。
7. **首次启动与验收**：人类完成首次设置并信任主机；AI 记录版本、Build、激活状态、可用空间；再开始多轮重启测试。
8. **停止条件**：一旦出现内核卡死、硬件/供电异常或恢复失败，AI 应停止重复刷机，保留日志，转人工硬件检查，而不是继续暴力重试。

### 4.4 安全护栏（强烈建议写进提示词）

- 只用真实 USB 的设备做 checkm8；**不要**在 WSL/USBIP 或 VM 内执行 pwn，也不要将它们的失败误判为设备无效。
- 校验 IPSW 文件，保存所有构建和驱动操作的日志；使用检查点。
- 不重复执行已完成或已失败过的破坏性阶段；不对 s1、LLB、Erase 恢复做未经确认的操作。
- 区分“工具 stdout 成功”和“设备状态真实变化”；以 `irecovery -q`、PnP 序列号、PID/MODE、`ideviceinfo` 的结果为准。
- 不把 ECID、UDID、序列号、用户路径、完整原始日志上传到公开 PR。
- 当设备不能持续启动时，停止软件重试；优先评估电池/供电和硬件。

### 4.5 本次 AI 辅助的实际结果

- AI 帮助补齐了 Linux 构建环境的多个缺口（SDK/xcrun/codesign/KPF/tweaks/binpack），并在 Windows 上反复尝试 gaster/openra1n 与 USB 重新枚举，最终第一次启动成功。
- AI 也留下了教训：提前把“重复启动”作为硬验收；不要围绕 PWND/IBFL 的 stdout 反复猜测，而要尽早用 verbose 内核日志定位；在出现内核卡死/电池嫌疑后应尽早停止。
- 重复启动失败、Sileo bundle seal、后续恢复失败和最终设备退役，不是 AI 能单方面解决的；这份 PR 只记录事实，不把“AI 参与”当成质量保证。

### 4.6 可复用的 AI 提示词

```text
你在帮助我用 Refract 把 iOS 16.7.16（tvOS 16.6 内核 + iPhone 8 Plus 用户态）安装到
iPhone 6 Plus（iPhone7,1 / n56ap，A8，16 GB，原 iOS 12.5.8）上。主机是 Windows 11 + WSL2
Ubuntu 24.04，没有真实 Mac。设备可以进入 DFU。请先只做环境审计，不要修改设备：

1) 阅读仓库文档 docs/n56/README.md、docs/n56/16.md 和 13/14/15 的相关章节；
2) 运行 tools/doctor.py --target n56-ios16，列出缺失依赖、macOS-only 调用和主机限制；
3) 检查 5 个 IPSW 是否齐全、可用空间、是否已有 SSHRD ramdisk 和 LLB 备份；
4) 给出一个分阶段计划，明确哪些步骤会写分区/LLB/数据，哪些步骤必须停下来请我确认；
5) 所有命令和输出写入日志；每个阶段结束用 irecovery -q、PnP/服务状态或 ideviceinfo 验证真实设备状态；
6) checkm8 只能用真实 USB 主机；不要在 WSL/USBIP 或 VM 中执行 pwn；
7) 在安装完成后，至少做 3 次冷启动/重启测试并记录停点；如果失败，不要反复执行破坏性恢复；
8) 不要把 ECID、UDID、序列号或本机路径写进任何公开文档。

在开始任何格式化 s1、写 LLB、清空数据或 Erase 恢复之前，必须先问我。
```

## 5. 测试结果

### 5.1 时间线

| 日期 | 事件 |
| --- | --- |
| 2026-12-17 | 安装 iOS 16.7.16 到 s4/s5；完整 checkm8 链跑通；首次启动进入正常模式；完成设置、激活；主机读取到版本与激活状态 |
| 2026-12-18 | 首次设置后的多次重启卡在早期内核初始化；恢复原系统 iOS 12.5.8 的尝试失败；SSHRD ramdisk 内核也在早期驱动挂住；设备退役 |

### 5.2 First boot 的启动链（本次实际观察到）

- `patch-rootfs` 全部 finalize 成功；
- `slots rebuild 16-1` 生成 iBSS、iBEC、DeviceTree、TrustCache、KernelCache、logo 启动镜像；
- Windows 原生 gaster 触发 checkm8，经过重新枚举得到 `PWND:[GASTER]`（service=WINUSB）；
- `dfu-clear-reset` 后发送 iBSS，设备从 `IBFL:1C` 到 `IBFL:1D`；
- 发送 iBEC 后进入 Recovery（PID 1281），再发送 logo、DT、TC、KC，`bootx` 后以正常 iPhone（PID 12A8）出现；
- 主机读出 `ProductVersion=16.7.16`、`BuildVersion=20H392`、`ActivationState=Activated`。

这条链只证明**首次启动**成功；没有证明可以重复启动。

### 5.3 已观察到的功能与验证范围

| 项目 | 本次结果 | 说明 |
| --- | --- | --- |
| 安装到 s4/s5 | 已验证 | 独立 System16/Data16，Data 加密，rootless |
| 首次启动 / 首次设置 | 已验证 | 2026-12-17 成功进入正常模式；触摸/显示参与设置流程 |
| 激活 / 主机识别 | 已验证 | i4Tools/AMDS 读到版本与 `Activated` |
| 内部存储 | 已验证 | 约 14.9 GB，总可用约 2.57 GB |
| 加密 Data16 | 已验证 | 上游配置默认；本次启动成功 |
| 再次重启 / 冷启动 | **失败** | 停在早期内核初始化；停点不稳定 |
| 长时间稳定性 | 未验证 | 首次成功之后即进入重启失败排查 |
| Sileo 启动 / 完整 bundle seal | 未验证 | 安装时只做逐文件 ad-hoc 签名，跳过 bundle verify |
| 基带/电话、相机、蓝牙、待机等 | 未做完整验收 | 上游功能矩阵有相关实现；本报告不把它们视为本机已验收 |
| 有线启动脚本完整复跑 | 未验证 | 各阶段脚本实测过；一键脚本未在成功后再次从 DFU 整段复跑 |

上游 `docs/n56/16.md` 的“现状”表列出了项目已实现的功能。本报告不重复宣称这些全部在本机验收；我们的实测重点是安装、首次启动、激活和后续重启可靠性。

### 5.4 最终设备状态

- 设备没有变砖：BootROM DFU、pwn、iBSS、iBEC 仍能响应；
- 任何内核都未能完成启动；最后一次 SSHRD iOS 12.5.8 内核日志停在：

  `AppleDieTempController::cpuPerfControllerArrivelHandler: boot_dVF_Factor 0x00010000`

  之前 `AppleKeyStore`、`AGX` 等已初始化；没有看到 panic，但 USB 不再枚举；
- 由于随后的 Erase 恢复尝试，原先安装的 iOS 16 已不可用并视为丢失；
- 最终设备退役。

## 6. 已解决的问题

| 问题 | 解决方式 | 验证 |
| --- | --- | --- |
| 没有 Mac 的构建环境 | 补齐 iPhoneOS 16.5 SDK、IOKit TBD/头文件，写 xcrun、codesign、LLVM install-name-tool 的 Linux shim | 构建出 kernelcache 和 rootfs，最终首次启动成功 |
| APFS FUSE 路径不识别 | `core/dmg.py` 识别 fuse，复用挂载，调整路径 | 系统镜像可被构建/安装 |
| Linux 上的 `codesign` 缺能力 | identifier、entitlements/DER、detached 签名、4K 页、逐文件 Sileo 签名 | 4K 页签名和安装流程通过；Sileo bundle seal 仍是缺口 |
| KPF 在 Linux 下编不过 | Mach-O→ELF 符号映射，section GC，替代 dead_strip | KPF 编过并参与生成/启动的 kernelcache |
| tweaks/ellekit 的 macOS 依赖 | xcrun、LLVM install-name-tool、7z 解 HFSX 并补相对符号链接 | 构建和安装流程完成 |
| 16 GB 空间不足 | 格式化原 s1，腾出空间安装 s4/s5 | 安装成功；代价是没有本机回退 |
| checkm8 在虚拟化 USB 下失败 | 改用原生 Windows 的 gaster/openra1n，并通过 USB 重新枚举得到 PWND | 首次启动链走通；但可靠性低，需人工重试 |
| 首次启动与激活 | 完成完整 checkm8 → iBSS → iBEC → Recovery → bootx，并完成设置/信任 | i4Tools 读到 iOS 16.7.16、20H392、Activated |

## 7. 未解决的问题

1. **重复启动/重启稳定性（最关键）。** 首次设置后多次重启停在内核早期初始化阶段；两次 verbose 停点分别出现在 `AppleKeyStoreTest` 和 `AGX`，最后阶段出现 SSHRD 内核停在 `AppleDieTempController`。没有找到可复现的软件修复。该问题使“日常使用”不成立。
2. **Sileo 的完整 app bundle seal。** Linux 上只能逐 Mach-O 文件重签，无法重建 `_CodeSignature/CodeResources`；安装时跳过 bundle verify。Sileo 是否能正常启动未确认。
3. **广泛的功能验收不足。** 本机没有完成基带/电话、相机、蓝牙、长时间待机、传感器等完整验收。上游有实现不等于这台设备已通过验收。
4. **有线与 pwn 状态机不可靠。** gaster 可能打印 PATCH 成功但没有 PWND；需要 usbipd 重新枚举；PWND 后 iBSS 上传仍可能因 USB 状态失败。一键脚本没有在成功后再次从 DFU 完整复跑。
5. **必须系留启动。** LLB=logo，每次开机进 DFU；没有主机就无法进入 iOS 16。
6. **没有本机回退。** 原 s1 的 iOS 12 被格式化；后续尝试恢复 iOS 12.5.8 失败：Windows i4Tools 两次 Erase 恢复都在 Recovery Restore Phase 完成后、RestoreOS 之前断开并报 4045；WSL idevicerestore 因 USB/IP 观察不到 iBSS 重枚举而中止；SSHRD 内核最后也卡死。
7. **最终根因未定位。** 最后所有内核都在早期启动阶段失败，可能与电池/供电/PMU 或这台设备的硬件状态有关；没有足够证据归因于某一个 Refract 补丁。iOS 16 系统分区在恢复尝试后已不可用，设备退役。

## 8. 给上游 / 维护者的建议

1. **在 iOS 16 文档中区分“已实现”与“已验证”。** 可以在 `16.md` 的“已知问题”或单独的 field-report 链接中，补充一条社区实测备注：首次启动成功不等于可重复启动；提醒用户把连续冷启动/热启动作为验收门槛。
2. **把恢复路径写进安装前置条件。** 特别是 16 GB 设备：如果为了腾空间格式化 s1，就没有本机可启动回退；建议在文档中把“先备份数据与 LLB、确认恢复路径”写成硬前置条件。
3. **收编 Linux 主机适配，或给一个明确的支持状态。** 本次在无 Mac 的 Linux/WSL 上补齐了大量构建适配；如果上游愿意，我可以再准备一份代码/补丁 PR（本次 PR 只做文档）。
4. **考虑 Sileo bundle seal 的正式解决路径。** 目前文件级签名能过安装检查，但不是 codesign 的完整 bundle seal；如果 Sileo 是验收项，建议在 Mac 上重封或使用正确封签的包，并在文档中明示。
5. **让启动脚本具备确定性。** 用实际设备状态（PnP/InstanceId、`irecovery -q` 的 PWND/IBFL/MODE、PID）而不是工具 stdout 判定成功；对 usbipd/WinUSB/libusbK 切换、服务占用和 iBSS 重试给出可重复的失败检测。
6. **保留这篇报告作为“负面结果”参考。** 首次成功、重复启动失败、随后恢复失败、最终退役，这些信息对评估 A8 iPhone 6 Plus 的可持续性同样有价值，能避免其他人把一次性成功当作可交付产品。

## 9. 对老设备的结语

老设备不是只能被“升级”或“淘汰”二选一。它可以被认真测试、被记录、被用到最后一刻；但它的寿命、存储和回退空间都是真实存在的边界。这次实验证明了一台 2014 年的 A8 手机确实可以运行 iOS 16.7.16，也提醒了我们：**一次开机成功，不等于每天都能醒来。**

对老设备最好的尊重，可能不是把它硬塞进一个不属于它的新版本，而是给它留下可回退的路，保留它的数据，在它撑不住的时候让它休息。它最后停在了内核日志上，但这一次它被认真试过。把这条边界写下来，也是给下一位尝试者的一份保护。

## 附录：证据与补充

- 启动标志画面：`assets/ios16-startup-logo.jpg`
- 最后一次内核 verbose 挂住画面：`assets/ios16-kernel-hang.jpg`
- 图片文件在本 PR 包的 `assets/` 中；如果要将它们随报告一起入库，请放到与报告同级的 `assets/` 目录（即 `docs/n56/assets/`）。如果只在 PR 评论里上传附件，请删掉报告中的这两行路径引用，或按维护者习惯调整。
- 本次没有把 ECID/UDID/序列号、完整主机路径、原始日志放入公开文档；如维护者需要进一步定位，可在私下提供脱敏后的日志。
- 报告中的工具/命令以上游 `docs/n56/` 当前版本为准；本 PR 只增加文档，不修改 Refract 代码或功能声明。
