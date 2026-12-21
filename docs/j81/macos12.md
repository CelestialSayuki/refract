# J81 · macOS 12.6

iPad Air 2（J81 / A8X）上的 macOS 12.6（21G115），系统装在独立的 `macOS 12` / `macOS 12 - Data` 卷上。内核用原机 iPadOS 15.8.8（19H422）的，用户态是 macOS 12.6 原版，arm64e 改写成 A8X 能跑的 arm64。

| 项目 | 规格 |
| --- | --- |
| SoC | A8X `t7001`，arm64（无 PAC、无 LSE） |
| 内存 | 2 GB |
| PMU | d2207 |
| 触摸芯片 | `multi-touch,j82` |
| codec | cs42l81 |
| 充电 IC | k48 |
| 存储 | 16 GB NAND，APFS 容器按 macOS 层级合成 `disk1`，卷名 `disk1sN` |

## 可用

| 功能 | 说明 |
| --- | --- |
| 显示与触摸 | 横屏由 SkyLight 内部合成，触摸翻译成指针、滚动、右键 |
| Wi-Fi、蓝牙 | 蓝牙键盘配对可用 |
| 音频、摄像头 | 麦克风录音要 GUI 用户身份并授权（TCC） |
| Touch ID | 录入、验密、解锁 |
| 睡眠与唤醒 | 睡眠后按电源键从内存唤醒，已实测 1 分钟与 5 分钟两轮 |
| 电池 | 健康状态与最大容量正常显示；充电提示音可用 |
| Apple ID | 可登录，两步验证页面是 WebKit，需要网络通畅（网络差时会卡到 30 秒超时） |
| 屏幕键盘 | `refract-osk`，设置助理、登录窗口与锁屏自动显示，桌面上点菜单栏图标显示/隐藏；标签跟随系统键盘布局 |
| 磁盘 | "关于本机 → 储存空间"显示内置磁盘图标 |
| JIT | WebKit 的 JIT 可用，PAC 指令由内核陷入模拟 |
| iPad 激活栈 | iPadOS 的 `mobileactivationd` 与 `fairplayd.A2` 改名并列装在系统卷，向 Albert 完成真激活，状态 `Activated`（见"iPad 激活栈"） |
| 推送（apsd） | apsd 使用 iPad 激活出的设备身份连接 APNs：`apsctl status` 中 production 环境 `courier status: Connected`，已收到公共令牌 |

## 不可用

| 功能 | 现状 |
| --- | --- |
| FileVault | 不可用。A8X 的 sepOS 不提供 macOS 的卷密钥绑定与启动前解锁；`kc.securetoken` 只是软件 SecureToken（解锁记录存 Data 卷），不是真 FileVault。 |

## iPad 激活栈

`rootfs.ios_activation` 把 iPadOS 15.8.8 的 `mobileactivationd`、`fairplayd.A2` 原样搬来，改成 `refract-ios-mad`、`refract-ios-fairplayd`，Mach 服务名换成 `com.refract.*`，与 macOS 自带的同名守护进程并存。

- 以 LaunchAgent（`gui/501`）运行，只在有客户端连接时拉起，**需要有人登录**：SEP 引用密钥只能在用户会话域里创建。状态目录归 uid 501。
- 缺的库由桩 dylib（`tools/ios_activation/stubs.m`）顶替：lockdown、ReverseProxy、ManagedConfiguration、FindMyDevice、MobileStoreDemoKit，并转发容器目录、钥匙串、服务名查找，把 `__progname` 改回原名（FairPlay 按它放行）。
- MSUDataAccessor 要读 DT `/chosen` 的 `boot-uuid`、`boot-objects-path`，iOS 的 DT 没有，桩库在 mad 进程内拦截并返回固定值（**不能写进 DT**：内核看到 `boot-uuid` 会按它找根卷，开机 panic）；`apticket.der` 放在系统卷 `System/Volumes/Preboot/<标识>/System/Library/Caches/`，Preboot 本身不挂载。
- 验证记录用的 CA 放在 `/System/Library/Lockdown/`。mad 默认在未激活时按工厂证书（Raptor）验记录，而 Albert 对如实上报版本的本机下发 iPhone Activation 链，桩库把 `UseFactoryCertificates` 固定为 NO。
- 流程（Tunnel1）：`createTunnel1SessionInfo` → POST `albert.apple.com/deviceservices/drmHandshake` → `createTunnel1ActivationInfo` → POST `deviceActivation` → `handleActivationInfo`。mad 对 `ActivationRandomness` 校验，整个流程必须在同一个 mad 进程里完成。
- 登录后 `refract-ios-activate`（LaunchAgent）检查状态：未激活就按上述流程激活，随后把激活身份（Apple iPhone Device CA 签发的设备证书和私钥，钥匙串组 `lockdown-identities`）导出到 `/private/var/db/refract-ios-identity/`；失败（如没网）每分钟重试。目录变化会触发 `com.refract.ios.apsd-identity` 重启 apsd。
- apsd 的 arm64e 切片带一条弱依赖 `refract-apsid.dylib`（`tools/apsd_identity/apsid.m`）：目录里有身份文件时，把 apsd 管理器和信使取身份的几处换成这份身份，不再向 Albert 申请（macOS 的 apsd 自己拼的请求会被判"未知设备"）；没有文件时 apsd 照旧。
- 重启后没有自动登录时守护进程不会运行，登录后才可用。

## Home 键与电源键

按键链路：内核里的 AppleM68Buttons 驱动设备树 `/buttons`，把电源键（`hold`）报成 HID 消费类页 0x0C/0x30（Power），Home 键（`menu`）报成 0x0C/0x40（Menu），音量键报成 0x0C/0xE9、0xEA。macOS 的 HID 事件系统（WindowServer）能收到这些事件，但 macOS 不处理 Menu，按 Power 也不会睡眠。`rootfs.hardware_buttons` 装了 LaunchAgent `com.refract.homed`（`/usr/libexec/refract-homed`），LoginWindow 会话和 Aqua 会话里各跑一个。它只监听这两个键，不拦截事件，所以按键唤醒和 Touch ID 解锁照常工作。两个会话里只有占着控制台的那个会动作。没有按键时它不占 CPU：不轮询，也不开定时器。

- **Home 键**：只在桌面上起作用，条件是已登录、没锁屏、没开屏保、设置助理已完成、屏幕亮着。单击显示桌面，再按一次恢复窗口；松开后要等 0.3 秒确认不是双击才动作。双击打开调度中心。按住 0.6 秒打开启动台，到时间就动作，不用松手。在登录窗口、锁屏界面、设置助理里，或者屏幕熄灭时，按 Home 只会唤醒屏幕，和以前一样。
- **电源键**：短按（松手时不到 1 秒）先锁屏再睡眠。在登录窗口、锁屏界面和设置助理里短按会直接睡眠。按住 2 秒弹出"重新启动/睡眠/关机"对话框，从不直接关机。按住 1–2 秒之间松手不做任何事。屏幕熄灭或系统睡眠时按电源键只唤醒；唤醒后 1.5 秒内的按键也不算。macOS 自己对这一下有反应时（已经开始睡眠），代理不再重复。Home 和电源键一起按时，两个键各自的动作都不做（桌面上改为截屏，见下一条）。
- **截屏**：在桌面上同时按 Home 键和电源键，和 iPad 一样截屏。实现方式是发 ⌘⇧3，截图存到桌面，有快门声和缩略图；两个键各自的单击动作不会执行。偏好 `com.refract.homebutton ComboScreenshot`（默认 YES）。
- **关机或重新启动后**，必须从 Mac 重新连线引导一次才能回到 macOS（iPad 单独开机进的是 iPadOS）。睡眠依赖 NVRAM 一条的修复（`hk_nvram_perm` 防止 common 分区被写满，否则睡眠时 `capturing sleep ART` panic）。
- 授权：二进制在信任缓存里，签名带 `com.apple.private.hid.client.event-monitor`，以及 `com.apple.private.tcc.allow` = 输入监控（ListenEvent）、PostEvent（后备快捷键用）、AppleEvents（给 loginwindow 发关机对话框和睡眠），不会弹窗。
- 偏好每次按下时读取，改完立即生效。写入方式：`defaults write <域> <键> <值>`；全局设置用 `sudo defaults write /Library/Preferences/<域> …`。时长要用 `-float` 写入，无效值按默认值处理并记日志：

  | 域 | 键（默认值） |
  | --- | --- |
  | `com.refract.homebutton` | `Enabled`（YES）、`SingleAction`（`showdesktop`）、`DoubleAction`（`missioncontrol`）、`LongAction`（`launchpad`）、`DoubleWindow`（0.3，0.15–1.0）、`LongPress`（0.6，0.3–3.0）、`Debug`（NO，设为 YES 时每次按键记一条日志）。动作可选 `showdesktop`、`missioncontrol`、`appwindows`、`launchpad`、`none`；`DoubleAction` 设为 `none` 时单击松手立即动作 |
  | `com.refract.powerbutton` | `Enabled`（YES）、`ShortAction`（`sleep`，可选 `sleep`、`lock`、`none`）、`LongAction`（`dialog`，可选 `dialog`、`none`）、`LongPress`（2.0，1.0–10.0）、`ShortMax`（1.0，0.2–`LongPress`） |

- 端口配置里写 `"hardware_buttons": False` 可以不装（重装 rootfs 时删掉旧代理）。
- 上机核对：

```sh
/usr/libexec/refract-homed --list            # 带 * 的一行是 AppleM68Buttons，应能在 HID 事件系统里找到
defaults write com.refract.homebutton Debug -bool YES
log stream --predicate 'subsystem == "com.refract.homed"'   # 按 Home 应记"页 0xc 用途 0x40"，电源键记"用途 0x30"
launchctl print gui/$UID/com.refract.homed | grep -E 'state|pid'
```

## 构建

```text
python3 refract.py --device j81 build --system macos12-1
python3 refract.py --device j81 slots rebuild macos12-1
python3 refract.py --device j81 boot --system macos12-1
```

补丁组按 `ports/j81.py` 的 `patch_groups`：`shared`、`system/macos12`、`device/j81`、`device/t7001/macos12`。

需要的 IPSW 放在 `ipsw/`：

```text
ipsw/iPad_64bit_TouchID_15.8.8_19H422_Restore.ipsw   # 原机，提供内核、DT、固件
ipsw/UniversalMac_12.6_21G115_Restore.ipsw           # macOS 用户态
```

启动参数有设备记录里的自定义值时，默认值（`systems/macos12.py`）不生效，改默认后用 `slots set --bootargs` 同步。`kernelmanagerd=1` 必须在里面。

## 补丁要点

内核（`patches/device/t7001/macos12/kc`）：

- `kc.hw_model_identifier`：`hw.model` 报 `iPad5,3`。
- `kc.amfi_map_jit`：MAP_JIT 不再要求 iOS 的 `dynamic-codesigning`。
- `kc.multiple_jit`：一个进程可以有多个 MAP_JIT 区域（iOS 版 xnu 只许一个，第二次 `mmap(MAP_JIT)` 返回 EINVAL）。.NET 等会建多个 JIT 区域的 macOS 程序因此能启动，例如 osu!lazer 不再报 `Failed to create CoreCLR, HRESULT: 0x8007000E`。
- `kc.vm_max_address`：用户地址空间上限 63GB → 256GB（页表本身是 38-bit），`vm_map_exec` 保留表里的 GPU Carveout 384GB → 16GB；照 macOS 内核的同一张保留表和 `MACH_VM_MAX_ADDRESS` 站点改。另把建用户 map 时按内存取上限的那段改成直接取 256GB（macOS 同款）。已上机：开机正常，96GB+64GB 的大映射放得下，jsc 不需要 gigacage 补丁；nano zone 要固定高地址，38-bit 放不下，由 DSC 补丁 `nanozone` 默认不启用（等价 `MallocNanoZone=0`），不再预留也不再打印 abandoned。GPU 是否受影响待验证。
- `kc.macos_lse_emul`（`patches/lib/lse_emul.S`）：A8X 没有的指令交给内核陷入模拟，包括 LSE、CAS、RCPC2、DIT、FJCVTZS（JSC 的 JIT 运行时生成；系统库里静态的也不改写，换成 FCVTZS 在 |x| ≥ 2³¹ 时饱和，JS 会算错），以及 JIT 运行时生成的 `RETAB`、`BLRAA`、`PAC*`、`AUT*`。JIT 页用户态可写时，内核把指令原地换成原生指令。
- `kc.kext_collection_type`：已加载 kext 的集合种类报 `Primary`，kernelmanagerd 才会收这些条目。
- `kc.nand_internal_icon`：内置磁盘取 `Internal.icns`。

用户态（`patches/system/macos12/impl/rootfs`、`patches/device/t7001/macos12/impl/rootfs`）：

- `lse_tramp.py`（DSC 补丁，排在最后）：系统库里 A8X 没有的 LSE/CAS/CASP 原子指令和 FP16 的 `FCMP(E) Hn`、`FMOV Hd,#imm`，原来每条都陷入 `kc.macos_lse_emul`（约 450 ns），这里在构建时换成 `b 跳板`，跳板是原生 LDXR/STXR（LDXP/STXP、FCVT）代码，每次 5–40 ns。只处理基础库、界面、图形、音视频、网络、WebKit/JSC、Swift/SwiftUI（`WHITELIST`），不写死地址：在用户自己的缓存上找指令、做保守活跃性分析选临时寄存器（不够就保存在红区以下的栈上）、把跳板放进不属于任何节的全零区。21G115 上换了 61 578 处（LSE/CAS/CASP 56 394、FP16 5 184），归为 4 717 + 908 种形状；同形状的跳板除回跳外逐字相同。验证工具 `tools/lse_tramp/`：`gen.py` 生成每种形状的测试并核对构建结果与计划逐字一致；`lse_check` 对照真指令（Apple Silicon Mac）或内核模拟（A8X）比较全部寄存器、NZCV、内存，并做多线程计数/加锁/CASP 双计数；`fp16_check` 另比较 v0–v31 与 FPSR。上机实测：内核模拟占用的 CPU 时间，空闲 49% → 0.6%，打开 App 时 26% → 0.4%，网页 25% → 0.2%；`pthread_mutex` 加解锁 900 → 81 ns，`CFRetain/Release` 约 1000 → 169 ns，信号量 920 → 55 ns；控制中心 74% → 41%（单核占用）。App 自己的二进制不在缓存里，仍由内核模拟。
- `kernelmanagerd.py`：只留 bundle id → 路径的查询，与 iPadOS 的 driverkitd 并存；`IOStorageFamily.kext` 的资源保留在系统卷里。
- `akd_identity.py`：akd 对 Apple ID 服务器报 `J81AP`（弱依赖 dylib，配置在 `/private/var/db/refract-akd-identity.plist`）。
- `apsd.py`：给 apsd 插弱依赖 `refract-apsid.dylib`（见"iPad 激活栈"）。
- 其余：`mobileactivationd.py`、`securityd.py`、`biometrickit.py`、`touchid_*.py`、`oobe_keyboard.py` 等。
