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

## 内存（2 GB）

内核是 iPadOS 的，带 jetsam：可用内存低于水位线时按档位从低到高杀进程（Mac 的内核没有这一步，所以 macOS 自带的表放在这里不合适）。

- **jetsam 表**（`rootfs.jetsam`）：以 macOS 自带的 `com.apple.jetsamproperties.Mac.plist` 为底，只抬档位、不降。launchd 遇到两份 jetsamproperties 会报错，所以只改原来那一份。档位（0–21）：

  | 档位 | 进程 |
  | --- | --- |
  | 19 | WindowServer、hidd、watchdogd、`com.refract.trackpadd`（触摸）、`com.refract.osk` 与 `com.refract.osk-login`（桌面和登录窗口的屏幕键盘） |
  | 18 | loginwindow、configd、logd、runningboardd、coreservicesd、opendirectoryd、securityd、UserEventAgent、diskarbitrationd、fseventsd、powerd、kernelmanagerd、driverkitd、keybagd、cfprefsd、distnoted、trustd、tccd、sandboxd、`com.refract.osk-grant`、`com.refract.sshd`、`com.refract.console` |
  | 12 | coreaudiod、bluetoothd（蓝牙键盘）、airportd、mDNSResponder、oscard、`com.refract.rotate`、`com.refract.autobrightness` |
  | 11 | Dock、SystemUIServer、控制中心、通知中心、Finder（表里同时写 `com.apple.finder` 和 `com.apple.Finder`，launchd 按哪个查都一样） |
  | 10 | 前台 App（原表的 App 默认值） |
  | 其余 | 原表的默认值，比 App 低，内存紧张时先被杀，用到时由 launchd 再拉起 |

  底表若是 0–210 刻度（macOS 13 起），整表按 ÷10 折回内核的 0–21。不经 launchd 起的进程（终端里跑的命令等）在内核默认档 18。
- **单进程内存上限**：表项里的键是 `Active/Inactive` × `Soft/Hard` `MemoryLimit`（MB）。Soft 不致命：超了只记一次 EXC_RESOURCE，进程照常跑，但内存紧张时 iOS 内核会先杀超了自己上限的进程（highwater，不看档位），launchd 再拉起；Hard 一超就杀。表里没写上限或写 -1 的进程落到 `max_task_pmem=1024` 这个系统级上限，**它是致命的**：超过 1 GB 立即被杀（macOS 自带的表里 WindowServer 就是 -1，在 Mac 内核上等于不限）。所以 WindowServer、hidd、loginwindow、watchdogd、`com.refract.trackpadd`、`com.refract.osk`、`com.refract.osk-login` 另写 1536 MB 的软上限（Active、Inactive 都写，去掉同一项的 Hard 键；原表更大时保留），其余进程的上限沿用原表，失控的普通进程仍在 1 GB 处被杀。
  上机核对：`launchctl print system/com.apple.WindowServer | grep -i jetsam`（应为 `jetsam priority = 19` 和 `jetsam memory limit (active, soft) = 1536 MB`，没有 `hard`）、`launchctl print gui/501/com.refract.osk | grep -i jetsam`、`launchctl print system/com.apple.watchdogd | grep -i jetsam`；被杀的记录看 `log show --last 1h --predicate 'eventMessage CONTAINS "memorystatus"'`。
- **交换文件**（`vm_compressor=4` + `com.refract.swapfile-prefix`）：iOS 内核默认把交换文件建在 `/private/var/vm`（Data 卷），开机任务等 VM 卷挂上后把 `vm.swapfileprefix` 改成 `/System/Volumes/VM/swapfile`。VM 卷 2 分钟内没挂上就以非零退出，launchd 60 秒后重跑，直到设成功；本次开机还没用过交换（`vm.swapusage` 的 total 为 0）时顺手清掉上次残留的 swapfile。结果写统一日志和 `/private/var/log/refract-swap.log`。
  上机核对：`sysctl vm.swapfileprefix vm.swapusage`、`ls -l /System/Volumes/VM`、`log show --last boot --predicate 'senderImagePath CONTAINS "logger" AND eventMessage CONTAINS "swapfileprefix"'`。交换文件每个 1 GB，数量由内核限制；16 GB 机型要留意剩余空间（`df -h /System/Volumes/VM`），APFS 容器满了内核不再建新的交换文件，接着就是 jetsam 杀进程。
- **Hardware 卷**：`com.refract.hardware-volume` 改为常驻的 `refract-hwvol`，阻塞在 kqueue 的文件系统挂载/卸载事件上，diskarbitrationd 卸掉 Hardware 卷就重挂；不再每 3 秒跑一次 `mount | grep`。上机核对：`mount | grep Hardware`、`log show --predicate 'subsystem == "com.refract.hwvol"'`。

## 温控

- 现状：macOS 12 的 thermalmonitord 只有 Mac 机型的模型（"no thermal model for device"），J81 上没有持续温控；兜底只有 SoC 自己的 dietempctl（设备树 `loop-release-temp` 80 ℃）和 tempsensor 的 `alarm-temp` 100 ℃。长时间高负载会一直跑满，直到硬件保护。
- 电量计插件要的 `OSThermalNotificationCurrentLevel`（`gasgauge_compat.c`）不再恒报 Normal：先读 iOS 的 `com.apple.system.thermalstatus`，没人写时按 macOS 的 `com.apple.system.thermalpressurelevel` 换算，都没人写时仍是 Normal。上机核对：`notifyutil -g com.apple.system.thermalpressurelevel`（空闲时应为 0）。
- **j81 已开启，但目前实际什么都不装**（补丁本身默认关）：`ports/j81.py` 写了 `"ios_thermalmonitord": True`，`rootfs.ios_thermal` 想把 iPadOS 15.8.8 自带 J81 温控模型的 thermalmonitord 整个搬来顶替 macOS 版（模型与标定都在 Apple 的二进制里）。构建时逐条检查它的依赖在 macOS 上是否存在，缺就不装。21G115 上它依赖的 `Celestial`、`MobileWiFi`、`AppleBasebandManager` 三个框架都没有，所以一次真实构建的日志里是"ios_thermalmonitord：macOS 缺 …"，设备上仍是 macOS 版，**J81 现在仍然没有持续温控**。要让它真正生效，得先补上这三个依赖（移植或桩库），或者改掉 thermalmonitord 对它们的依赖，这一步还没做。下面的观察项和风险是给依赖补齐以后用的：它会直接控制 CPU/GPU 性能上限和背光上限，读不到传感器时可能保守降频。
- **开机后要看的**：
  ```sh
  pgrep -l thermalmonitord                                            # 应有一个常驻进程
  log show --last 10m --predicate 'process == "thermalmonitord"' | tail -n 30   # 不应有 dyld 报错、反复退出
  launchctl print system/com.apple.thermalmonitord | grep -E 'state|runs|last exit'
  pmset -g therm                                                       # 平时：No thermal warning level，CPU_Speed_Limit 100
  log stream --predicate 'process == "thermalmonitord"'                # 跑一会儿高负载，看压力等级与降频决定
  hidutil list --matching '{"PrimaryUsagePage":0xff00,"PrimaryUsage":5}'   # 温度传感器
  ```
  要关掉的症状：不热时也明显变慢、`CPU_Speed_Limit` 长期低于 100、亮度被压低拉不上去、thermalmonitord 反复崩溃重启；或者反过来，长时间高负载后机身烫手却从不降频（模型在 macOS 上没起作用）。
- **关掉**：`ports/j81.py` 改成 `"ios_thermalmonitord": False`，或只改这个系统的记录：`refract.py slots set <编号> --setting ios_thermalmonitord=false`；然后 `sudo refract.py patch-rootfs --system <编号>`、`sudo refract.py build --system <编号>`（TrustCache 跟着变）再启动。设备上换回 macOS 原版的 thermalmonitord 与 launchd 配置，不用重装、不清数据。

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

默认启动参数（`systems/macos12.py`）：

```text
amfi_get_out_of_my_way=1 cs_enforcement_disable=1 max_task_pmem=1024 IOUSBDeviceController-configuration=standardBringup kernelmanagerd=1 ipc_control_port_options=0 vm_compressor=4
```

- 不再带 `wdt=-1`：硬件看门狗保留，内核卡死会自动复位。
- `max_task_pmem=1024`：单进程物理内存的系统级上限 1 GB，**致命**（超过立即被杀）；jetsam 表里没写上限（或写 -1）的进程都落到这个值。关键进程的 1536 MB 非致命软上限见上面"内存"一节。
- 默认值改了以后，没存自定义值的系统下次 `build` 自动用新值；存了的要自己用 `slots set --bootargs` 改。
- 上机核对：`sysctl kern.bootargs`。
- 设备记录里存了自定义值（`slots set --bootargs`、GUI）时，自定义值整体替换默认值，`kernelmanagerd=1` 必须在里面。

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
