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
| Touch ID | 录入可用；解锁要开 `kbtoken`（双系统默认不开，此时解锁退回密码，见"Touch ID 与设备钥匙包"） |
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

## Touch ID 与设备钥匙包

### 链路

- **录入**：`TouchID.prefPane` 带一条弱依赖 `bkenrollfix.dylib`。面板要发 CredentialSet（A8X 的 sepOS 回 0x101）时，dylib 取面板里的登录明文，在 GUI 会话里 spawn `refract-bktok`；bktok 用 AppleKeyStore selector 0x26 对会话包 -3（`kc.aks_session` 解析成登录用户的包）算出 AuthToken，面板改用 `authtoken` 录入。`biometrickitd`（`biometrickit.py`）把 catacomb 改走 SU 命令、录入命令的设备组清零，模板存在 root 的 `Library/Catacomb`，只可靠支持 uid 501。录入不依赖设备包口令。
- **解锁**：锁屏/登录窗口经 LocalAuthentication（coreauthd）问 biometrickitd，后者读 SEP 的 SKS 状态（Mesa 命令 39）。位 3（0x8）是解锁令牌，`biometrickit.py` 只补位 9（0x200），其余如实上报；令牌在且没有锁定位时才去匹配。匹配成功后 loginwindow 走 PAM，pam_aks 要求用户钥匙包是解开的，`touchid_unlock.py` 让锁屏不锁用户包（A8X 的 sepOS 解不开 macOS 的用户包）。
- **为什么要设备包口令**：A8X 的 iOS sepOS 只在设备钥匙包（systembag，AKS handle 0）有口令、并用口令解开过时才发解锁令牌，否则匹配报 FingerOnTokenExpired。`refract-kbtoken`（LaunchDaemon `com.refract.kbtoken`）在 biometrickitd 起来后给设备包设随机口令；令牌每用一次就没了，看门狗"锁上设备包再用口令解开"重发（不改口令），不行才清口令重设（改口令，每次开机限 64 轮）。
- **先录指纹，后发令牌**：SEP 至少录过一个指纹才发解锁令牌（上机实测：首次开机还在设置助理、没录指纹时，旧版连试 60 轮全部落空，用掉 60 次预算后退出；录好指纹再重启任务立即成功）。现在 kbtoken 设口令前先用 `bioutil -c -s` 数已录入的指纹：一个都没有就常驻等待（设备包保持无口令、不扣预算，每分钟数一次），录入后马上设；数不出来时照常试。每批最多 6 轮，落空后清回无口令继续等，指纹数增加或解锁/登录通知时再试一批（两批之间至少隔 5 分钟，逐次翻倍到 1 小时）；首次设口令最多用到预算只剩 16 次，余下留给看门狗。所以首次开机后只要在"系统偏好设置 → 触控 ID"里录好指纹，不用手动重启任务。看门狗补发失败后若发现指纹已被删光，也会先停下等录入。`--status` 会显示已录入的指纹数和本次开机剩余的改口令次数。
- **锁定**：连续输错后 SEP 置锁定位（0x02/0x04/0x10/0x40/0x100），loginwindow 提示输入密码。密码解锁后 `refract-osk` 发 `com.refract.unlocked`，kbtoken 再做一次"锁上再解开"复位。这个通知谁都能发：IOConsoleUsers 明确显示锁着/未登录时不复位，两次复位至少隔 60 秒（逐次翻倍，上限 1 小时）。21G115 的会话字典里没有 `CGSSessionScreenIsLocked`，所以这层防护主要靠限速。

### 风险与默认值

- **数据静态保护形同虚设（设计如此）**：口令明文存在 `/private/var/db/refract-kbtoken`（root 600），锁屏不锁用户钥匙包，checkm8 设备的启动链又无法保护，拿到设备的人能读出 Data。
- **双系统风险（issue #34，未上机证实）**：改设备包口令（设或清）会改写 macOS 和 iPadOS 共用的 SEP 口令存储（口令槽位、NVRAM 的 `com.apple.System.sep.art` 等），iPadOS 的口令和数据可能从此失效。早先怀疑是 BAG1 被轮换，静态分析 21G115 的用户态后排除了：`KBSaveKeyBag` 只写明文 plist、不理会 roll 参数，也没有代码引用 BAG1 标签；#34 的报告也说明 BAG1 没变。反过来，在 iPadOS 里设或改口令会轮换 BAG1，macOS Data 的 `systembag.kb` 就解不开了，所以双系统下 iPadOS 也不要设口令和 Touch ID。所以：
  - 单系统（macOS 占了原机 System/Data，没有其他系统）：自动开启；
  - 双系统：**默认不开**，不写 `/usr/libexec/refract-kbtoken.allow`，不装新任务；
  - 明知风险仍要开启：`REFRACT_KBTOKEN_DUALBOOT=1`（或目标里 `touchid_kbtoken_dualboot: True`）再装一次。

### 不开 kbtoken 时

- 指纹可以录入；锁屏和登录窗口提示"需要输入密码"，不会尝试指纹，密码照常。其他用到 Touch ID 的地方（App 内验证、`sudo` 等）预计同样退回密码（未上机确认）。
- 第一次打开触控 ID 面板时弹说明（可勾"不再提示"，记在 `com.refract.touchid`）。
- 旧安装（kbtoken 一直开着）留在 Data 卷上的 `/Library/LaunchDaemons/com.refract.kbtoken.plist` 重装后还在，会拉起新的 kbtoken。它见没有 allow 文件就只清理、不改口令：
  - 设备包无口令：口令文件改名为 `refract-kbtoken.stale`（不删，以防磁盘上还有带口令的旧包），删掉旧任务并卸载；
  - 设备包还带旧口令：保留任务，只在设备包上锁时用旧口令解开，日志提示手动清除。
- 手动命令（root，ssh 登录 macOS 后）：

  ```sh
  /usr/libexec/refract-kbtoken --status                     # 只读：设备包状态、SKS 状态、相关文件
  /usr/libexec/refract-kbtoken --clear-passcode             # 只打印风险说明
  /usr/libexec/refract-kbtoken --clear-passcode --confirm   # 用存下的口令把设备包清回无口令（issue #34 风险同设口令）
  ```

### 关于 BAG1 检查

`refract-systembag` 每次开机都用 BAG1 locker 解 `Data:/keybags/systembag.kb`，并要求 locker 的 IV 等于文件里的 `_MKBIV`，所以 macOS 能正常进桌面就说明 BAG1 没变。但这**不能**说明 issue #34 的问题没有发生：#34 改坏的是 SEP 里共用的口令状态，不是 BAG1。要观察的是 SEP 的口令状态（例如 AppleKeyStore 相应选择子的返回）和 NVRAM 里 `com.apple.System.sep.art` 的变化，具体方法还没有上机确认。在那之前，双系统请保持 kbtoken 关闭。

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
