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
| 查找我的 Mac | 开不了。它的令牌 `fmm-mobileme-token-FMM` 要存进 NVRAM，common 分区太小，`hk_nvram_perm` 拦了所有 `fmm-*`（见"Wi-Fi 与蓝牙"的 NVRAM 一条）。 |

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

## Wi-Fi 与蓝牙

- **apple80211 ioctl 权限**（`kc.wlan_ioctl_open`）：按 macOS 的分工，读（`SIOCGA80211`）任何进程都能发，CoreWLAN、菜单栏、设置助理照常列网卡和读状态；写（`SIOCSA80211`：开关电源、关联/断开、信道、国家码、功率、建 AWDL/P2P 接口）要 root 或 iOS 的 `com.apple.wlan.authentication`。macOS 12 的关联、扫描都由 root 的 airportd 代发，普通应用经 XPC 找它。上机核对：普通用户跑 `/System/Library/PrivateFrameworks/Apple80211.framework/Versions/Current/Resources/airport -I` 能出信息；普通用户跑 `airport -z`（断开）失败、`sudo airport -z` 成功；菜单栏能扫到并连上网络。
- **MAC 地址不随机**：macOS 12 没有"私有 Wi-Fi 地址"；iOS 驱动的扫描地址随机化由 iOS 的 wifid 下发，这里没有 wifid，探测和关联都用网卡的真实 MAC（未上机抓包确认）。
- **国家码**：iOS 由 wifid 按定位/基带设驱动的国家码，这里没有 wifid，驱动停在自己的默认区域，部分信道可能只能被动扫描或不可用。目前没有改动。
- **NVRAM**：common 分区只有 2032 字节，睡眠时 SEP 的 ART（`com.apple.System.sep.art`）也存在里面；被 Mac 变量写满后，睡眠时 AppleSEPManager panic（`capturing sleep ART`）。内核钩子 `hk_nvram_perm`（`hooks.S` 的 `.Lnvram_mac_vars`）只拦用户态对下面这些变量的**写**（按 KernelOnly 处理），内核自己不受限；**读和删**放行给 root（以及带 `com.apple.private.iokit.nvram-read-access` / `nvram-write-access` 的进程）：普通用户的 `nvram -p` 看不到它们，`sudo nvram -p` 看得到，`sudo nvram -d <名>` 能删。`*` 结尾的按前缀匹配。

  | 变量 | 谁写 | 说明 |
  | --- | --- | --- |
  | `Bluetooth*`、`bluetooth*` | bluetoothd | `BluetoothInfo`（配对设备，几百字节）、`BluetoothUHEDevices`、`bluetoothInternalControllerInfo` 等；配对记录照常存在 `/Library/Preferences/com.apple.Bluetooth.plist` |
  | `preferred-networks`、`preferred-count` | airportd | 已知 Wi-Fi 给 Mac 固件联网恢复用的副本；系统里的已知网络照常保存 |
  | `fmm-*` | FindMyMacd | `fmm-mobileme-token(-FMM)` 令牌（几百字节以上）、`fmm-computer-name`、远程锁定/抹盘用的 `fmm-*` |
  | `efi-*` | bless、diskmanagementd、固件更新程序 | Mac EFI 的启动设备、恢复、固件更新变量（如 `efi-boot-device(-data)`，XML 设备路径，几百字节） |
  | `LocationServicesEnabled` | locationd | |
  | `prev-lang:kbd`、`prev-lang-diags:kbd`、`lca_has_keyboard` | 语言与地区、Language Chooser | 给 Mac 固件登录界面用（`lca_has_keyboard` 被拦后的处理见 `oobe_keyboard.py`） |
  | `IASInstallPhaseList`、`IASCurrentInstallPhase` | macOS 安装器 | |
  | `SystemAudioVolume`、`SystemAudioVolumeDB` | 音频系统 | Mac 固件的开机音量 |

  - **“查找我的 Mac”开不了**：它的令牌要写进 NVRAM，被拦后开启应当失败（未上机验证具体表现）。这是有意的取舍：令牌一项就能占掉 common 分区的一大块。
  - 名单只放 j81 的 iBoot 不读（iBEC 字符串里没有）、内核权限表也没有专门条目的 Mac 变量。iBoot 读的 `auto-boot`、`boot-args`、`backlight-level`、`battery-health`、`ota-*`、`com.apple.System.boot-nonce` 等不拦。`IONVRAM-SYNCNOW-PROPERTY` / `IONVRAM-FORCESYNCNOW-PROPERTY` 不是存储的变量，只是让内核立即写回，拦了不省空间，也不拦。`boot-image`、`StartupMute`、`SystemAudioVolumeExtension`、`SystemAudioVolumeSaved` 在内核的系统变量表里，体积很小，暂不拦；Apple 芯片 Mac 的 bless 写的 `boot-volume` 也很小，暂不拦。
  - **删掉早先留下的变量**：装这版内核之前（钩子还没有或还拦着删除时）写进去的 Mac 变量会一直占着空间，现在可以删：

    ```sh
    sudo nvram -p | cut -f1 | grep -E '(^|:)(Bluetooth|bluetooth|preferred-|fmm-|efi-|LocationServicesEnabled|prev-lang|lca_has_keyboard|IAS|SystemAudioVolume)'
    sudo nvram -d BluetoothInfo                                # 逐个删，名字照上面列出来的抄
    ```

    写依旧被拦，删掉后不会再长回来。`sudo nvram -c`（清空全部）也会清掉它们，但会连 `boot-args`、`auto-boot` 等一起清，不建议。列表里名字带 `40A0DDD2-77F8-4392-B4A3-1E7304206516:` 前缀的是系统 GUID 下的变量，删时要带上前缀；系统 GUID 下内核另有名单/entitlement 限制，root 也可能删不掉（与这个钩子无关）。
    操作码核对（21G115 宿主内核）：`verifyPermission` 第一个参数 1 读、2 写、3 删、4 Obliterate、5 Reset，钩子只把 2（和未知的 0）判成 KernelOnly。
  - 名单外的 Mac 变量仍能写进来。核对占用：

    ```sh
    sudo nvram -p                                              # 全部变量（名单里的变量普通用户看不到，要 sudo）
    sudo nvram -x -p | wc -c                                        # XML 总长，粗看总量（含标签和 base64，比实际占用大）
    sudo nvram -p | awk -F'\t' '{print length($2), $1}' | sort -rn | head   # 按长度找大变量（%xx 转义后的长度，二进制约放大 3 倍）
    ```

    出现几百字节以上的陌生变量时，确认 j81 的 iBoot 不读它，再把名字加进 `.Lnvram_mac_vars`。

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

- 设备记录里存了自定义值（`slots set --bootargs`、GUI）时，自定义值整体替换默认值，但 `bootargs_required` 里的必需项（`amfi_get_out_of_my_way=1`、`cs_enforcement_disable=1`、`IOUSBDeviceController-configuration=standardBringup`、`kernelmanagerd=1`、`ipc_control_port_options=0`、`vm_compressor=4`）缺了会自动补上，日志里会打出补了什么。自定义值里同一个键写了别的值（如 `vm_compressor=2`）时按用户的值，只打警告。
- 默认值改了以后，没存自定义值的系统下次 `build` 自动用新值；存了的要自己用 `slots set --bootargs` 改（必需项不用写）。
- 上机核对：`sysctl kern.bootargs`。

SSH ramdisk（安装、删除系统时用）：生成镜像时 dropbear 换成包装脚本（`-E`，日志写 stderr 再丢进 `/dev/null`），`-v` 控制台不再每秒刷 `failed lookup … requestor = dropbear`；只有确认 dropbear 支持 `-E` 才换。代价是 dropbear 自己的报错也看不到：SSH 连不上要排查时，把 `state/j81/sshramdisk` 改名挪开，设 `REFRACT_RAMDISK_QUIET=0` 再引导一次 ramdisk（按原样重新生成，日志照旧走 syslog/控制台）。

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
