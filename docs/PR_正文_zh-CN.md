# PR 标题（建议）

`docs(n56): add iPhone 6 Plus iOS 16.7.16 field report (first boot works, repeat boot does not)`

## 目的

补充一份来自真实设备的 Refract `n56-ios16` 实测报告，让后来者看到完整的边界：**安装、首次启动、激活都成功了；但首次设置后的重复启动失败了；最后设备退役。** 希望这份记录能帮助维护者和老设备用户区分“首次可启动”与“可作为日常系统”，补充上游文档的验收视角和恢复/回退警告。

这是一个**仅文档**的 PR，不修改代码、功能或签名行为。

## 建议改动

- 新增：`docs/n56/ios16-iphone6plus-field-report.md`（即本 PR 包中的 `ios16-iphone6plus-field-report.zh-CN.md`）。
- 可选：把 `upstream-16-addendum.md` 的短备注加到 `docs/n56/16.md` 的“已知问题”附近；是否采用完全由维护者决定。
- 可选：将证据图作为 PR 评论附件，或在维护者同意后放到 `docs/n56/assets/`（本 PR 不强制要求）。
- 不改现有功能声明；若维护者更希望把报告放到其他路径或改成英文版，我可以调整。

## 测试设备

- iPhone 6 Plus（`iPhone7,1` / `n56ap`，A8/T7000，16 GB）
- 原系统 iOS 12.5.8（16H88）
- 目标 iOS 16.7.16（20H392）：tvOS 16.6 内核 + iPhone 8 Plus 16.7.16 用户态
- 主机：Windows 11 + WSL2 Ubuntu 24.04（没有真实 Mac）；构建/安装主要在 WSL 中，checkm8 使用原生 Windows 工具链
- 唯一标识（ECID/UDID/序列号）已从公开稿中省略，可在私下提供。

## 结果摘要

**已验证：**
- 安装到 s4/s5（System16/Data16），Data 加密，rootless palera1n。
- 首次启动进入正常模式；完成首次设置和设备激活。
- Windows 主机通过 i4Tools/AMDS 读取到 `ProductVersion=16.7.16`、`BuildVersion=20H392`、`ActivationState=Activated`。
- 首次启动后内部存储约 14.9 GB，可用约 2.57 GB。

**未通过/未解决：**
- 首次设置后，多次重启停在**早期内核初始化**阶段，无法再次进入正常模式。两次 verbose 停点分别出现在 `AppleKeyStoreTest` 和 `AGX`；之后一次 SSHRD iOS 12.5.8 内核日志停在 `AppleDieTempController::cpuPerfControllerArrivelHandler: boot_dVF_Factor 0x00010000`，没有 panic，USB 也未再枚举。
- Sileo 应用完整 bundle seal 无法在 Linux 上重建；安装时使用了逐文件 ad-hoc 签名并跳过 bundle verify，Sileo 启动未确认。
- 没有本机回退：为了在 16 GB 设备上腾出 s4/s5，原 s1 iOS 12 被格式化。
- 后续尝试恢复 iOS 12.5.8：Windows i4Tools 的两次 Erase 恢复都在 Recovery Restore Phase 完成后、RestoreOS 之前断开并最终报 4045；WSL idevicerestore 因 USB/IP 观察不到 iBSS 重枚举而中止；设备最终退役。
- 基带/电话、相机、蓝牙、长时间待机等没有在本机完成完整验收；本报告不把这些当作已验收功能。

## 这份报告也记录了已解决的问题

- 无 Mac 主机上的构建链：补全 iPhoneOS 16.5 SDK、IOKit TBD/头文件、xcrun/codesign/install-name-tool shims、KPF 的 Mach-O→ELF 符号映射、tweaks/ellekit、binpack 7z 符号链接等。
- checkm8 启动链：原生 Windows gaster/openra1n → USB 重新枚举 → PWND/WinUSB → `dfu-clear-reset` → iBSS → iBEC/Recovery → bootx；第一次启动成功。
- 关键教训：工具 stdout 的 `ret: true` 不能替代设备真实状态检查；`slots install` 失败后不要重跑会清空 s4/s5 的破坏性阶段；应该尽早用 `-v` 内核日志而不是围绕 PWND/IBFL 猜状态。

## 希望维护者关注的问题

1. 是否可以在 `docs/n56/16.md` 的 iOS 16 部分增加一条“社区实测/连续重启需验证”的说明？本次是单台设备、可能是本机电池/供电或早期启动状态导致，尚不能归因于某个 Refract 补丁，但应在“日常使用”前提醒用户测试重复启动。
2. 对“无 Mac 的 Linux 构建适配”是否有兴趣？本次 PR 仅做文档，但相关 SDK/xcrun/codesign/KPF/tweaks 适配经验可以整理成后续补丁或单独 PR。
3. Sileo 的完整 bundle seal 是否有计划通过 Mac 重封或其他方式解决？文档中目前把 Sileo 列为可用，但本次构建在 Linux 上无法完成完整封签，未实际验证启动。
4. 是否希望在文档中增加 Windows 原生 checkm8/启动链的说明？它本次跑通了，但需要反复处理驱动与服务状态，不建议作为首选支持路径。

## 关于 AI 配置

报告第 4 节记录了一条 **AI 辅助主机配置**流程（终端/文件/USB 状态由 agent 负责，物理 DFU 按键、首次设置和观察屏幕由人负责）。如果这类内容不适合放进 Refract 文档，我可以把它拆成单独的 discussion 或博客，不作为上游文档的一部分。

## 对老设备的结语

老设备值得一次认真的尝试，但不值得为“新版本”押上唯一的数据和全部时间。这次实验让一台 2014 年的 iPhone 6 Plus 真正运行过 iOS 16.7.16，也清楚地展示了它的极限。希望这份记录能保护下一位尝试者：**先留退路、先测重启，再谈把实验品当日常机。** 当它确实撑不住时，让它休息，也是一次负责任的收尾。

---

*如维护者更习惯其他目录结构、文件名或英文正文，我可以在审阅后调整。*
