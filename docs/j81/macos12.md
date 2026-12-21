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

## 摄像头

分层仿 Mac 的 H13：DAL 插件 `AppleH6CameraInterface.plugin`（`camera_plugin.c`，跑在用摄像头的 App 里）经 XPC 找守护进程 `appleh6camerad`（`appleh6camerad.m`，借用服务名 `com.apple.appleh13camerad`），守护进程加载 iOS 15 的 `H6ISP.mediacapture`，帧以 IOSurface 发给插件。实现与构建见 `impl/rootfs/camera.py`。

- **方向**：后置传感器与前置差 180°。守护进程读 `refract-rotate` 发布的 `com.refract.display-rotation`（低 16 位是 DT 风格角度 `(360-R)%360`，与触摸插件同一换算；代理还没发布时读 DT `/chosen display-rotation`），只认两个横屏：R=90（Home 键在左，开机默认）时只转后置，R=270（Home 键在右）时只转前置；竖屏（`AllowPortrait`）沿用上一个横屏的判断，不做 90° 旋转。转屏后下一帧就按新方向出。画面不做镜像：Photo Booth、FaceTime 的预览镜像由 App 自己做，录下来的文件保持不镜像。所以后置的预览在这些 App 里也是左右反的（Mac 的 App 都当摄像头朝着用户）；存下来的文件是否镜像看 App（Photo Booth 有"编辑 → 自动翻转新项目"），插件和守护进程送出的帧本身不镜像。插件给前置报 `kCMIODevicePropertyLocationBuiltInDisplay`，后置报 `…ExternalDevice`；CMIO 没有"后置"这个位置，改不了 App 的预览镜像。上机发现两颗方向整体反了时：`sudo defaults write /Library/Preferences/com.refract.camera RotationInvert -bool YES`，下次从停止状态开流时生效。
- **拍照、录像与 OpenGL**：Photo Booth 拍照、QuickTime 录像会用到 OpenGL。上机实测 OpenGL 借 Metal 走 GPU（DSC 补丁 `gl_renderer`）时，这两个操作会让 GPU 固件报 firmware-detected lockup，进程被内核终止；不打 `gl_renderer`、让 OpenGL 用软件渲染时不会。
- **默认格式**：插件默认选不超过 1920×1080 的最大格式（同尺寸优先最高帧率不低于 30 里最低的那档），更大的格式仍可在 App 里选。要转 180° 的那颗每帧都在 CPU 上转（vImage），格式越大越费电。
- **两颗不能同时开**（A8X 的 ISP 限制）：后开的优先。被停的那颗的 App 画面冻住（插件收到 `paused`），后开的那颗没人用了，守护进程按被停那颗最后一次的格式和帧率重新开流（`resumed`），冻住的画面自动恢复；恢复失败时插件把流标成停止（`stopped`）。
- **多个 App 同时用同一颗**：格式由先开的 App 定。另一个 App 要求不同格式时，开流返回 `kCMIODevicePermissionsError`（`!hog`），不会在别人录像时改分辨率；格式相同则共享画面。帧率是整颗摄像头共用的，最后一次设置生效（按格式自身的范围夹取，上限 120）。
- **限流**：每个 App 最多 2 帧没有回执，App 卡住时守护进程对它丢帧（也不再为它做旋转），XPC 队列不会无限堆积。
- **空闲退出**：没有任何 App 连着（插件的 XPC 连接全部断开）、没有任何流、也没有任何订阅，持续 30 秒，守护进程才退出，下次有 App 访问时由 launchd 拉起（要重新初始化 ISP，第一次打开摄像头会慢一点）。有 App 开着（哪怕没开流）守护进程就一直在。插件收到连接中断后自动重连；守护进程崩溃时插件把正在运行的流重新开起来。插件初始化时守护进程不可达，会在 1、2、4…128 秒后重试。
- **调用超时**：插件发给守护进程的每个同步请求（列设备、开流、停流、改帧率）最多等 10 秒（冷启动要拉起守护进程、建 ISP 设备，所以不是 5 秒）；超时按失败返回给 App（开流失败、设备暂时不可用），App 不会卡死在 CoreMediaIO 的调用里。超时后守护进程才回的回复直接丢掉。
- **使用中信号**：任一摄像头开流/停流时发 Darwin 通知 `com.refract.camera.on` / `com.refract.camera.off`，并把 `com.refract.camera.inuse` 的状态设为 1/0。目前没有界面指示（绿灯）；`notifyutil -g com.refract.camera.inuse` 可查。守护进程异常退出时状态可能停在 1，下次启动时清零。
- **访问控制**：连接时核对 euid（root 或当前控制台用户）、App 沙盒的 `device-camera`、hardened runtime 的 `com.apple.security.device.camera`；每次开流再核对一次控制台用户（快速切换用户后原用户的 App 开不了）。TCC 授权仍由 App 侧的 CoreMediaIO/AVFoundation 做，守护进程不重复查。

上机核对：

```sh
log stream --predicate 'process == "appleh6camerad" OR subsystem == "com.apple.cmio.DAL.AppleH6CameraInterface"'
notifyutil -g com.refract.camera.inuse          # 开着摄像头时 1
notifyutil -g com.refract.display-rotation      # 状态（十进制）除以 65536 的余数：270 = R=90，90 = R=270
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
