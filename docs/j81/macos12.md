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
| 显示与触摸 | 横屏由 SkyLight 内部合成，自动旋转只在两个横屏方向间切换并经黑场过渡（见下文“转屏与触摸”）；触摸翻译成指针、单指移动即左键拖拽（拖窗口、拉选择框、选字）、双指滚动（甩动有惯性）、长按右键、双指轻点右键、捏合缩放（原生放大手势）；落在屏幕键盘或其浮动按钮上的触摸按下即按下（可按住连发），不做长按右键 |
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

## 转屏与触摸

自动旋转默认只在两个横屏方向之间切换，竖着拿时保持当前横屏方向；转屏时整屏先淡入黑色（180 ms），在黑屏下由 SkyLight 重配置显示器，等新角度发布（重配置结束后 0.25 s，屏幕键盘与各应用已重新布局）再淡出（250 ms），视频等内容在黑色下照常播放。开始变黑时就发布"转屏中"，变暗期间的点按会被丢弃；整个黑屏阶段最长 2.4 s，到期无论 SkyLight 是否完成都会恢复画面。锁屏界面上遮罩放进锁屏层级的空间，放不进去时直接切换。"减少动态效果"打开时淡入淡出缩短到 80/120 ms；系统 1 分钟平均负载超过 CPU 核数的 2 倍时缩短到 100/140 ms。淡入淡出由 Core Animation 驱动（动黑色图层的不透明度），不依赖 `refract-rotate` 主线程逐帧推进；遮罩窗口不声明为不透明，不会让下面的窗口变成"被遮挡"。

偏好在 `com.refract.rotate` 域（用户域优先；全局用 `sudo defaults write /Library/Preferences/com.refract.rotate …`）：`AllowPortrait`（默认 NO，设为 YES 后四个方向都转）、`FadeEnabled`（默认 YES）、`FadeOutMs`（默认 180，0–400）、`FadeInMs`（默认 250，0–1000）。数值要用 `-int` 写入，无效值按默认值处理。改完执行 `notifyutil -p com.refract.rotate.config` 立即生效；`FadeEnabled` 从 NO 改为 YES 需要重启代理（`launchctl kickstart -k gui/$UID/com.refract.rotate`）。

触摸（WindowServer 里的 `touch_plugin.c`）：单指落下时指针移到手指处，单指当鼠标用：移动即左键拖拽，从按下的位置开始（拖窗口、在桌面上拉选择框、选字、拖文件）；没有移动就松手是左键单击，按住不动超过 `LongPress`（0.7 s）再松手是右键（`LongPressRightClick` 可关）。滚动用双指：双指平移是带阶段的精确滚动，内容跟着手指走，甩动有惯性；双指轻点是右键；捏合发 macOS 原生的放大（magnify）手势，和触控板捏合一样（`PinchEnabled`、`PinchThreshold`、`PinchAxis`）。滚动增益是 `ScrollSpeed`（默认 0.1，范围 0.01–8，像鼠标的 DPI：手指移动 1 pt 发出的滚动量）。理论上 1 就是内容贴着手指走，但 21G115 上机实测 1 时手指划一点内容就走很远，0.25 仍偏快，应用那一层还有放大，原因没查清，所以默认取 0.1。惯性只在抬手时手指速度超过 `MomentumMinVelocity`（默认 300 pt/s，按手指速度算，不随 `ScrollSpeed` 变）时才有。macOS 还会把滚动当滚轮再加速一次，划得稍快内容就飞出去；关掉滚轮式滚动加速后跟手得多：`defaults write -g com.apple.scrollwheel.scaling -float -1`，下次登录生效。方向默认是内容跟着手指走，并按"自然滚动"偏好补偿，上机方向反了时把 `ScrollInvert` 设为 YES。`OneFingerScroll` 设为 YES 时改成另一套单指手势：在 `HoldToDragDelay`（0.4 s）之内移动超过 `TapSlop`（10 pt）是滚动，先按住不动满 0.4 s 再移动才是左键拖拽，从屏幕边缘握持带（`EdgeBand`）落下的单指移动不滚动；上机时"按住再拖"不够可靠，拉选择框、拖窗口常被滚动吃掉，所以默认关。`HoldToDrag` 大于 0 时不动按住即按左键。计时一律用 HID 事件自带的时间戳，系统卡顿不会把点按变成拖动。参数与校准在 `/Library/Preferences/com.refract.touch.plist`（须 root 所有、不可被他人写），改完 `notifyutil -p com.refract.touch.config`；`Debug` 设为 YES 时每个触点记一行日志，便于调参。

触摸方向以 WindowServer 自己的 Core Animation 显示方向为准（`CAWindowServerDisplay` 的 `orientation`），插件在自己的后台队列里读，读到的值同时发布给 `refract-rotate`（`com.refract.display-rotation.actual`）。这些 CA 方法没有文档说明可以跨线程调用，插件做了这些防护：显示器列表（`displays`）只在"安静期"枚举，也就是 `refract-rotate` 没有置"转屏中"、插件启动和代理上一次发布都已过去 1 s 以上，枚举时先复制一份再遍历；枚举到的显示对象 retain 住缓存起来，转屏中和刚发布过时只读这个对象的方向，不碰列表。读取没有改到 WindowServer 主队列上做，因为没有核实过它的主线程总会处理主队列。代理发布同一角度、又没有置"转屏中"时（代理重启、兜底核对、唤醒后角度没变），插件不再当作转屏，进行中的拖动、滚动不会被打断。

如果怀疑 WindowServer 崩溃与读方向有关，在 plist 里把 `UseWindowServerOrientation` 设为 NO（默认 YES），再执行 `notifyutil -p com.refract.touch.config`。之后插件不再调用任何 CA 方法，触摸改用 `refract-rotate` 发布的角度（代理自己退回 `CGDisplayRotation`），不用重新构建。缺点是新会话按用户显示偏好重配置时，`CGDisplayRotation` 偶尔会读错（见 `rotate.c` 开头的说明）。核对：`log show --last 5m --predicate 'subsystem == "com.refract.touch"' | grep -E 'WindowServer 屏幕方向|UseWindowServerOrientation'`。

插件用到的 `IOHIDEvent*` 函数都是私有导出，全部在载入时用 dlsym 解析，不做强导入。核心函数缺了任何一个，插件就不做代理，直接交出原生插件；可选的（阶段、事件标志）缺了只关掉对应功能，并记一行日志。

### 窗口按钮触摸放大

窗口左上角的关闭、最小化、缩放三个按钮直径只有十几 pt，手指很难点准。`rootfs.winbuttons`（`impl/rootfs/winbuttons.{m,py}`，端口配置 `window_button_targets`，默认开）装一个 LaunchAgent `com.refract.winbuttons`（`/usr/libexec/refract-winbuttons`，只在 Aqua 会话），用辅助功能 API 取**前台应用焦点窗口**这三个按钮的外接矩形，经 Darwin 通知 `com.refract.winbuttons` 发给触摸插件，插件把落在附近的点按吸到按钮上。按钮外观不变。吸附范围是按钮外接框向四周各外扩 `SnapRadius`（默认 8 pt，量到框的边），框下方更远处的工具栏、标签页不受影响。框在手指落下前必须已经 0.1 s 没变过，刚切换前台应用、刚移动窗口时这一下照原样点，不吸附。

- 发布格式同屏幕键盘区域：64 位状态 `x<<48 | y<<32 | 宽<<16 | 高`，主屏上的归一化坐标 × 65535，左上角原点、界面当前方向；0 表示没有。AX 坐标本来就是以主屏左上角为原点、y 向下的点坐标，换成 AppKit 坐标后用与 `refract-osk` 相同的打包和外扩取整。
- 发 0 的情况：窗口没有这些按钮（无边框窗口）、全屏、已最小化、外接矩形大于 200 × 60 pt、前台是本项目自己的进程（`/usr/libexec/refract-*`）、转屏中（`com.refract.display-rotation` 的位 17）及转屏后屏幕尺寸还没跟上、锁屏、本会话不在控制台（快速用户切换），以及退出时。
- 事件驱动，空闲时不唤醒：前台应用切换、焦点窗口/主窗口变化、窗口移动/缩放/最小化/关闭、屏幕重配置、转屏、锁屏/解锁时才更新。拖动窗口时 50 ms 内的通知合并成一次，只取窗口位置、把按钮矩形平移过去。
- 授权：需要辅助功能权限。程序在 TrustCache 里，签名带 `com.apple.private.tcc.allow = [kTCCServiceAccessibility]`，预期不弹窗、不出现在"辅助功能"列表里也能用（**未上机验证**）。没有授权时日志里有一条"没有辅助功能授权"，只发 0；这时可以在系统偏好设置 → 安全性与隐私 → 隐私 → 辅助功能里加入 `/usr/libexec/refract-winbuttons`（文件选择框里按 ⌘⇧G 输入路径），授权变化后代理自己会重新检查。
- 关闭：`defaults write com.refract.winbuttons Enabled -bool NO`，然后 `notifyutil -p com.refract.winbuttons.config`，代理清掉位置并退出；恢复：`defaults delete com.refract.winbuttons Enabled` 后 `launchctl kickstart gui/$UID/com.refract.winbuttons`。全部用户都关：用 `sudo defaults write /Library/Preferences/com.refract.winbuttons …`。不装这个代理：端口配置 `"window_button_targets": False`，重建后重装 rootfs 补丁。

上机核对（没上机前以下均为预期）：

```sh
launchctl print gui/$UID/com.refract.winbuttons | grep -E 'state|pid'
log show --last 10m --predicate 'subsystem == "com.refract.winbuttons"'   # 应有"已启动，辅助功能已授权"
notifyutil -g com.refract.winbuttons      # 前台是 Finder 窗口时应为非 0；切到桌面（没有窗口）后为 0
notifyutil -w com.refract.winbuttons      # 拖动窗口时持续打印；松手后停止，空闲时不再打印
```

把值拆回四个数核对位置：`v=$(notifyutil -g com.refract.winbuttons | awk '{print $NF}'); for s in 48 32 16 0; do echo $(( (v >> s) & 65535 )); done`，每个数 ÷ 65535 × 屏幕点数（"关于本机 → 显示器"的分辨率，横向乘宽、纵向乘高）应约等于三个按钮在屏幕上的左、上、宽、高。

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
