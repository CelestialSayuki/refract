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
| 视频硬解码 | H.264 由 A8X 的 VXD393 解码，Safari 的网页视频也走它（MSE、HLS、MP4；720p60 时 GPU 进程占一个核心的 74% → 18%）；HEVC 是软解，VP9、AV1 不支持 |
| 视频硬编码 | H.264 由 A8X 的 AVE 编码（iPadOS 的 `H264H7.videoencoder`）：720p 约 290 帧/秒，1080p 约 170 帧/秒，软编是 28 帧/秒；录屏（`screencapture -v`）与 `avconvert` 已验证；Photo Booth 用摄像头录 13 秒，1376x918、29.9 帧/秒（还需要 #118 的修正，否则影片会作废）。QuickTime 录像待验证。没有 HEVC 硬编码 |
| 音频、摄像头 | 麦克风录音要 GUI 用户身份并授权（TCC） |
| Touch ID | 录入可用；解锁要开 `kbtoken`（双系统默认不开，此时解锁退回密码，见"Touch ID 与设备钥匙包"） |
| 睡眠与唤醒 | 睡眠后按电源键从内存唤醒，已实测 1 分钟与 5 分钟两轮 |
| 电池 | 健康状态与最大容量正常显示；充电提示音可用 |
| Apple ID | 可登录，两步验证页面是 WebKit，需要网络通畅（网络差时会卡到 30 秒超时） |
| 屏幕键盘 | `refract-osk`：标签跟随系统键盘布局，空格键上标当前输入源，三档大小（默认中档占屏宽 82%，1024×768 上每键约 55×50 点，最高不超过屏高的 43%），可拖动，松手后收回屏幕内；键盘是 Core Animation 图层，由 GPU 合成，按键不重画位图；弹出、收起、换大小和浮动圆按钮的平移、淡入淡出也是图层动画，由渲染服务插值，主线程忙时不掉帧（窗口只在动画期间临时放大，见 `osk_motion.m`）；按下高亮、松手才发，手指可滑到别的键纠正，按住发自动重复（删除、方向键按下就发）。熄屏、充电提示期间不显示，锁屏和登录界面显示出来之后才和浮动圆按钮一起淡入（等不到界面的通知锁屏最多 6 秒、登录窗口 4 秒）；设置助理期间平时只有浮动圆按钮，光标进输入框时弹出、离开时收起（手动打开的不自动收，手动收起后同一个输入框不再弹；辅助功能拿不到焦点时用圆按钮开）；登录窗口和锁屏自动弹出贴底边的全键盘（高度不超过屏高的 31%，不挡居中的密码框），也可以改成右下角的数字小键盘（`PasswordKeyboard`，见“Refract.app”一节），解锁后回到锁屏前的样子；桌面上默认收起，由菜单栏图标（右键选大小）和可拖动的浮动圆按钮开关，登录时恢复上次的开关状态（`defaults write com.refract.osk LauncherMode auto` 让圆按钮只在菜单栏用不了时出现）；默认让菜单栏常显（全屏 App 里也显示） |
| 磁盘 | "关于本机 → 储存空间"显示内置磁盘图标 |
| JIT | WebKit 的 JIT 可用；代码里的 PAC 指令第一次执行时由内核换成原生指令（JIT 区须可写，见 `rootfs/jsc_jit.py`） |
| iPad 激活栈 | iPadOS 的 `mobileactivationd` 与 `fairplayd.A2` 改名并列装在系统卷，向 Albert 完成真激活，状态 `Activated`（见"iPad 激活栈"） |
| 推送（apsd） | apsd 使用 iPad 激活出的设备身份连接 APNs：`apsctl status` 中 production 环境 `courier status: Connected`，已收到公共令牌 |

## 不可用

| 功能 | 现状 |
| --- | --- |
| FileVault | 不可用。A8X 的 sepOS 不提供 macOS 的卷密钥绑定与启动前解锁；`kc.securetoken` 只是软件 SecureToken（解锁记录存 Data 卷），不是真 FileVault。 |
| 查找我的 Mac | 开不了。它的令牌 `fmm-mobileme-token-FMM` 要存进 NVRAM，common 分区太小，`hk_nvram_perm` 拦了所有 `fmm-*`（见"Wi-Fi 与蓝牙"的 NVRAM 一条）。 |

## Touch ID 与设备钥匙包

### 链路

- **录入**：`TouchID.prefPane` 带一条弱依赖 `bkenrollfix.dylib`。面板要发 CredentialSet（A8X 的 sepOS 回 0x101）时，dylib 取面板里的登录明文，在 GUI 会话里 spawn `refract-bktok`；bktok 用 AppleKeyStore selector 0x26 对会话包 -3（`kc.aks_session` 解析成登录用户的包）算出 AuthToken，面板改用 `authtoken` 录入。`biometrickitd`（`biometrickit.py`）把 catacomb 改走 SU 命令、录入命令的设备组清零，模板存在 root 的 `Library/Catacomb`，只可靠支持 uid 501。录入不依赖设备包口令。
- **解锁**：锁屏/登录窗口经 LocalAuthentication（coreauthd）问 biometrickitd，后者读 SEP 的 SKS 状态（Mesa 命令 39）。位 3（0x8）是解锁令牌，`biometrickit.py` 只补位 9（0x200），其余如实上报；令牌在且没有锁定位时才去匹配。匹配成功后 loginwindow 走 PAM，pam_aks 要求用户钥匙包是解开的，`touchid_unlock.py` 让锁屏不锁用户包（A8X 的 sepOS 解不开 macOS 的用户包）。
- **为什么要设备包口令**：A8X 的 iOS sepOS 只在设备钥匙包（systembag，AKS handle 0）有口令、并用口令解开过时才发解锁令牌，否则匹配报 FingerOnTokenExpired。`refract-kbtoken`（LaunchDaemon `com.refract.kbtoken`）在 biometrickitd 起来后给设备包设随机口令；令牌每用一次就没了，看门狗"锁上设备包再用口令解开"重发（不改口令），不行才清口令重设（改口令，每次开机限 64 轮）。
- **先录指纹，后发令牌**：SEP 至少录过一个指纹才发解锁令牌（上机实测：首次开机还在设置助理、没录指纹时，旧版连试 60 轮全部落空，用掉 60 次预算后退出；录好指纹再重启任务立即成功）。现在 kbtoken 设口令前先用 `bioutil -c -s` 数已录入的指纹：一个都没有就常驻等待（设备包保持无口令、不扣预算，每分钟数一次），录入后马上设；数不出来时照常试。每批最多 6 轮，落空后清回无口令继续等，指纹数增加或解锁/登录通知时再试一批（两批之间至少隔 5 分钟，逐次翻倍到 1 小时）；首次设口令最多用到预算只剩 16 次，余下留给看门狗。所以首次开机后只要在"系统偏好设置 → 触控 ID"里录好指纹，不用手动重启任务。看门狗补发失败后若发现指纹已被删光，也会先停下等录入。`--status` 会显示已录入的指纹数和本次开机剩余的改口令次数。
- **锁定**：连续输错后 SEP 置锁定位（0x02/0x04/0x10/0x40/0x100），loginwindow 提示输入密码。密码解锁后 `refract-osk` 发 `com.refract.unlocked`，kbtoken 再做一次"锁上再解开"复位。这个通知谁都能发：IOConsoleUsers 明确显示锁着/未登录时不复位，两次复位至少隔 60 秒（逐次翻倍，上限 1 小时）。会话字典的 `CGSSessionScreenIsLocked` 平时没有，锁着时有没有两次上机记录不一致（早先记为没有，上游 #85 记为有），所以这层防护主要还是靠限速。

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
- 缺的库由桩 dylib（`patches/system/macos12/rootfs/activation/ios_stubs.m`）顶替：lockdown、ReverseProxy、ManagedConfiguration、FindMyDevice、MobileStoreDemoKit，并转发容器目录、钥匙串、服务名查找，把 `__progname` 改回原名（FairPlay 按它放行）。
- MSUDataAccessor 要读 DT `/chosen` 的 `boot-uuid`、`boot-objects-path`，iOS 的 DT 没有，桩库在 mad 进程内拦截并返回固定值（**不能写进 DT**：内核看到 `boot-uuid` 会按它找根卷，开机 panic）；`apticket.der` 放在系统卷 `System/Volumes/Preboot/<标识>/System/Library/Caches/`，Preboot 本身不挂载。
- 验证记录用的 CA 放在 `/System/Library/Lockdown/`。mad 默认在未激活时按工厂证书（Raptor）验记录，而 Albert 对如实上报版本的本机下发 iPhone Activation 链，桩库把 `UseFactoryCertificates` 固定为 NO。
- 流程（Tunnel1）：`createTunnel1SessionInfo` → POST `albert.apple.com/deviceservices/drmHandshake` → `createTunnel1ActivationInfo` → POST `deviceActivation` → `handleActivationInfo`。mad 对 `ActivationRandomness` 校验，整个流程必须在同一个 mad 进程里完成。
- 登录后 `refract-ios-activate`（LaunchAgent）检查状态：未激活就按上述流程激活，随后把激活身份（Apple iPhone Device CA 签发的设备证书和私钥，钥匙串组 `lockdown-identities`）导出到投递目录 `/private/var/db/refract-ios-identity/`（归 501）；失败（如没网）每分钟重试。系统域任务 `com.refract.ios.apsd-identity` 监视这个目录，立刻把证书和私钥搬进 root 专用的 `/private/var/db/refract-ios-identity-root/`（root 700、文件 600），内容变了才重启 apsd。私钥能冒充这台 iPad 连 APNs，不留在用户可读的地方。
- apsd 的 arm64e 切片带一条弱依赖 `refract-apsid.dylib`（`patches/system/macos12/rootfs/apsid.m`）：root 专用目录里有身份文件时，把 apsd 管理器和信使取身份的几处换成这份身份，不再向 Albert 申请（macOS 的 apsd 自己拼的请求会被判"未知设备"）；没有文件时 apsd 照旧。
- 重启后没有自动登录时守护进程不会运行，登录后才可用。

## Wi-Fi 与蓝牙

- **apple80211 ioctl 权限**（`kc.wlan`）：按 macOS 的分工，读（`SIOCGA80211`）任何进程都能发，CoreWLAN、菜单栏、设置助理照常列网卡和读状态；写（`SIOCSA80211`：开关电源、关联/断开、信道、国家码、功率、建 AWDL/P2P 接口）要 root 或 iOS 的 `com.apple.wlan.authentication`。macOS 12 的关联、扫描都由 root 的 airportd 代发，普通应用经 XPC 找它。上机核对：普通用户跑 `/System/Library/PrivateFrameworks/Apple80211.framework/Versions/Current/Resources/airport -I` 能出信息；普通用户跑 `airport -z`（断开）失败、`sudo airport -z` 成功；菜单栏能扫到并连上网络。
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
  - 名单外的 Mac 变量仍能写进来；内核另给睡眠 ART 预留 384 字节，会占到预留的写入返回 no space（`nvram_reserve.c`，未上机）。核对占用：

    ```sh
    sudo nvram -p                                              # 全部变量（名单里的变量普通用户看不到，要 sudo）
    sudo nvram -x -p | wc -c                                        # XML 总长，粗看总量（含标签和 base64，比实际占用大）
    sudo nvram -p | awk -F'\t' '{print length($2), $1}' | sort -rn | head   # 按长度找大变量（%xx 转义后的长度，二进制约放大 3 倍）
    ```

    出现几百字节以上的陌生变量时，确认 j81 的 iBoot 不读它，再把名字加进 `.Lnvram_mac_vars`。
## 精简后台服务与外观默认值

`rootfs.trim`（`rootfs/trim.py`）。每组一个端口配置开关，写在 `ports/ipad5.py` 的 macos12 项里，默认全部关闭，保留完整系统；要哪项开哪项（网页「系统设置」或 `slots set`）。建议打开 `trim_software_update`：本移植只支持 21G115，装了系统更新可能起不来。每个系统还可以在记录里单独覆盖（见下文"开关"）。

| 开关 | 停掉 / 改掉什么 | 保留什么 |
| --- | --- | --- |
| `trim_software_update` | `/Library/Preferences/com.apple.SoftwareUpdate` 的 `AutomaticCheckEnabled`、`AutomaticDownload`、`AutomaticallyInstallMacOSUpdates`、`CriticalUpdateInstall`、`ConfigDataInstall` 设为 false；`com.apple.commerce` 的 `AutoUpdate` 设为 false；停 `com.apple.SoftwareUpdateNotificationManager`（更新通知与角标）；`/etc/hosts` 里加一段 `# refract-trim begin/end`，把 `swscan.apple.com`（Safari 等推荐更新的目录）和 `gdmf.apple.com`（Apple 芯片的系统更新）指向 `0.0.0.0`/`::`，手点"软件更新"也列不出更新；开关关掉后开机时整段删掉 | `softwareupdated` 不停，App Store、"软件更新"面板和手动 `softwareupdate -l` 照常可用。本移植只支持 21G115，自动装上新版本就起不来。代价：XProtect、MRT 等安全数据也不再自动更新，"软件更新"面板一直显示没有更新。不拦的话，手点装上的 Safari 更新（实测 17.6）是没改写的 arm64e 程序、不在 TrustCache 里，Safari 显示禁止符号打不开；系统更新装上就起不来。App Store 的 App 更新不受影响 |
| `trim_find_my` | 停 `com.apple.icloud.findmydeviced`、`com.apple.icloud.findmydeviced.findmydevice-user-agent`、`com.apple.findmymacd`、`com.apple.findmymacmessenger` | `fmfd`（共享位置，信息 App 也用）、`searchpartyd`/`searchpartyuseragent`（物品）不停。"查找我的 Mac"本来就开不了（`fmm-*` 被 NVRAM 钩子拦了） |
| `trim_classroom_screentime` | 停 `com.apple.studentd`（课堂）、`com.apple.ScreenTimeAgent`、`com.apple.UsageTrackingAgent` | |
| `trim_tips_gamecenter` | 停 `com.apple.tipsd`、`com.apple.gamed` | `gamecontrollerd`/`gamecontrolleragentd` 不停（蓝牙手柄要用） |
| `trim_spotlight_content` | Spotlight 隐私排除里加 `/Users` 和 `/System/Volumes/Data/Users`（改 `/System/Volumes/Data/.Spotlight-V100/VolumeConfiguration.plist` 的 `Exclusions`），用户目录里的文件不再提取内容、也搜不到 | App、系统设置、`/Applications`、`/System` 照常索引和搜索。没改 mdimporter（改系统包要破签名，也会连带影响 App 元数据） |
| `trim_siri_suggestions` | 停 `com.apple.Siri.agent`、`siriknowledged`、`siriinferenced`、`suggestd`、`reversetemplated`、`knowledge-agent`、`proactiveeventtrackerd`、`parsec-fbf`（`duetexpertd` 在 21G115 上没有程序文件，找不到就跳过）；新用户首次登录时写 `com.apple.assistant.support` 的 `Assistant Enabled`=false、`com.apple.Siri` 的 `StatusMenuVisible`=false | `assistantd`/`assistant_service` 不停：听写要用（没有实体键盘时的另一种输入），Siri 关着时它们只按需启动。`biomed`/`BiomeAgent`、`siriactionsd`（快捷指令）、`parsecd`（Spotlight、Safari 联想）、`proactived` 不停 |
| `trim_analytics_submission` | `/Library/Application Support/CrashReporter/DiagnosticMessagesHistory.plist` 的 `AutoSubmit`、`ThirdPartyDataSubmit` 设为 false | ReportCrash、`analyticsd`、`SubmitDiagInfo` 与本地日志照旧；只是不上传 |
| `visual_defaults` | 每个用户（uid ≥ 501）首次登录时播种一次：墙纸设为静态纯色图（构建时按顺序在 `/System/Library/Desktop Pictures/Solid Colors/` 里找 `Space Gray Pro.png`、`Space Gray.png`、`Stone.png`、`Black.png`，都没有就取第一张 png/jpg） | 只做一次，之后用户可以在系统偏好设置里改回，不会再被改 |
| `reduce_transparency` | 默认**关**。开时首次登录播种 `com.apple.universalaccess reduceTransparency`=true（去掉 Dock、菜单栏、侧边栏的毛玻璃，省 GPU） | 只做一次 |

做法：

- **launchd 任务**：按 Label 精确匹配（凭 macOS 12 的经验，未离线核对），或按程序路径（已在 21G115 用户态里核对存在）匹配、且 Label 在本组允许列表里（本组列出的 Label 或它的 `Label.` 子项）——共用同一个程序、Label 不认识的任务不停，构建日志里每条匹配和每条被拒的都有一行；在 `System/Library/Launch{Daemons,Agents}` 里找；开着时层里放加了 `Disabled=true` 的副本，关掉时放系统盘上的原版，安装时覆盖回原样（同 `disable_background_gpu_analysis`）。一条都没找到的只在构建日志里提示，不报错。`Disabled` 只是默认值，可以临时 `sudo launchctl enable system/<Label>`（代理用 `gui/501/<Label>`）。
- **系统级偏好与 Spotlight 排除**：在 Data 卷上，装系统时写不进去，由开机任务 `com.refract.trim`（`/usr/libexec/refract-trim`，root，开关在构建时写进脚本）做。开着的组每次开机都核对，不对就改回；第一次改之前把原值记在 `/private/var/db/refract-trim/`，组关掉后下次开机按记录恢复并删记录——只在当前值仍是 trim 写的值时恢复，用户在那之后自己改过的保留不动。Spotlight：首次开机 mds 还没建索引库时最多等 10 分钟，没有就等下次开机；改配置时先冻住 mds，改完直接结束它，再由 launchd 拉起来读新配置（不给它写回旧配置的机会）。脚本无论怎么退出（出错、被杀）都会给 mds 补一个 SIGCONT，不会让 Spotlight 一直冻着。一次开机里试 2 次都没留住，就记下 `/private/var/db/refract-trim/spotlight.failed`，7 天内开机不再去冻、杀 mds（到期或删掉这个文件再试）。日志在 `/private/var/log/refract-trim.log` 和统一日志（`refract-trim`）。
- **用户默认值**：LaunchAgent `com.refract.firstlogin-defaults`（`/usr/libexec/refract-firstlogin-defaults`）。先等本用户的设置助理结束（最多 15 分钟），面板里的选择不会盖掉这里的默认值；做完在用户域 `com.refract.firstlogin` 记一笔。墙纸用 JXA 调 `NSWorkspace setDesktopImageURL`，不走 Apple 事件，不会弹"控制 System Events"的授权。某项失败时 2 分钟后重试，同一项失败 5 次就放弃。不管开关怎么设，它都会关掉滚轮式滚动加速（`defaults write -g com.apple.scrollwheel.scaling -float -1`，同"系统偏好设置"里关掉鼠标滚动加速，下次登录生效）：触摸滚动经 macOS 的滚轮加速后，划得稍快内容就飞出去，上机用 `hidutil` 临时关掉加速后明显跟手；所以这个代理总会装。已有用户下次登录时也会播种一次。

关掉打开过的某项：`slots set <编号> --setting <开关>=false`，重建后重跑 patch-rootfs。launchd 配置立即换回原版（重启后生效）；系统级偏好和 Spotlight 排除在下次开机按记录恢复。用户级的默认值只播种一次，关掉开关不会撤回，用户自己改即可；要让某个用户重新播种：`defaults delete com.refract.firstlogin`。

设置助理与已知影响（都没上机验证）：

- launchd 的 `Disabled` 在装系统时就写进了系统卷，首次开机的设置助理里这些服务已经停着。没有改成"设置完成后再 `launchctl disable`"：那要在开机任务里按每个用户写 launchd 覆盖表（代理在 `gui/<uid>` 域），没法离线验证，出错的后果（设置助理里卡住）比现在更难排查。所以**设置助理里**：
  - "Siri"选"以后/不启用"，"屏幕使用时间"选"以后设置"；选了启用也不会崩，只是服务停着不起作用；首次登录代理会在设置助理结束后把 Siri 设回关；
  - "Apple ID"建议选"以后设置"，进了桌面再到系统偏好设置里登录。打开过 `trim_find_my`、又要在设置助理里登录 Apple ID 的，先把它关掉（登录流程会去开"查找我的 Mac"，`findmydeviced` 停着时可能报错或停在那一页；未上机验证）。
  - 设置助理卡在某一页超过几分钟：长按电源键 2 秒出关机对话框重启（refract-homed），重启要连线引导；回到 Mac 上把对应的开关关掉，重跑 patch-rootfs + build 再启动。
- 登录 iCloud 时，"查找我的 Mac"会开不了或报错（本来就开不了），登录本身应不受影响；Game Center 会登录失败，游戏里的 Game Center 功能不可用。
- 系统偏好设置的"屏幕使用时间""课堂"面板可能空白或打不开；"软件更新"面板仍能手动检查。
- `com.apple.universalaccess` 在 Mac 内核上受 TCC 保护；这里的内核是 iOS 的，预计能写，写不进时日志里有"写不进 com.apple.universalaccess"，可以在系统偏好设置的辅助功能里手动打开。减少透明度在首次登录时写入，下次登录才完全生效。
- 本项目自己的组件（kbtoken、`refract-osk` 的解锁通知、激活栈、apsd 身份）都不依赖这些服务。

上机核对（root，ssh 登录 macOS 后）：

```sh
launchctl print-disabled system | head; launchctl print system/com.apple.icloud.findmydeviced 2>&1 | head -3
launchctl print gui/501/com.apple.suggestd 2>&1 | head -3        # 应提示找不到服务或已禁用
plutil -p /System/Library/LaunchAgents/com.apple.tipsd.plist | grep Disabled
defaults read /Library/Preferences/com.apple.SoftwareUpdate; defaults read /Library/Preferences/com.apple.commerce AutoUpdate
defaults read "/Library/Application Support/CrashReporter/DiagnosticMessagesHistory"
/usr/libexec/PlistBuddy -c "Print :Exclusions" /System/Volumes/Data/.Spotlight-V100/VolumeConfiguration.plist
ls /private/var/db/refract-trim; tail -20 /private/var/log/refract-trim.log
log show --last boot --predicate 'eventMessage CONTAINS "refract-trim" OR eventMessage CONTAINS "refract-firstlogin"'
sudo -u "$(stat -f %Su /dev/console)" defaults read com.refract.firstlogin   # 用户级播种结果
mdfind -name Safari | head -3     # App 仍能搜到
```

## 开关（端口默认值与每个系统的覆盖）

上面各节的开关（`ssh_usb_only`：SSH 只听回环、要插 USB，默认关，Wi-Fi 也能用密钥连；`trim_*`、`disable_background_gpu_analysis`、`visual_defaults`、`reduce_transparency`、`ios_thermalmonitord`、`brightness_floor`、`auto_brightness`、`hardware_buttons`、`window_button_targets`、`speaker_protection`）的默认值写在 `ports/ipad5.py` 或补丁里；每个系统的记录还可以单独覆盖（`volumes.json` 里系统的 `config.settings`），构建、patch-rootfs 时合到目标清单上（`core/target.apply_settings`）。能改哪些键由补丁声明（各补丁叶子的 `settings`，`core/patch.declared_settings`），拼错或类型不对（开关只认 true/false）直接报错。

另有一个各机型各系统通用的启动链开关 `refract_boot_logo`（默认 true，启动中显示 `core/boot_art/` 里的全屏 Refract 图，macOS 用横版；false 换回苹果原标），改后直接 `boot` 即可，不用重跑 patch-rootfs；尚未上机验证。

内核里可以单独关的改动也是启动链开关，默认都开，改后直接 `boot`（会重建内核）：

| 开关 | 补丁 |
|---|---|
| `kernel_mac_identity` | `agx_core_count`、`hw_model_identifier`、`kext_collection_type`、`nand_internal_icon` |
| `kernel_more_swap` | `swap_files`、`swap_first` |
| `kernel_low_jetsam` | `dt.memory_thresholds`：可用内存的 jetsam 水位线 5% → 2%（2 GB 的 iPad5,x 默认开；iPad mini 4 上机过，Air 2 还没有） |
| `kernel_ignore_cover` | `dt.smart_cover`、`kc.timer_wake_dark`：不认磁性保护套，合着时不再不停叫醒，睡着后磁铁也不亮屏（iPad mini 4 默认开，Air 2 默认关，未在 Air 2 上试过） |

```sh
.venv/bin/python refract.py --device j81 slots settings macos12-1            # 列出能改的开关：端口默认值 → 实际值，* 为覆盖
.venv/bin/python refract.py --device j81 slots set macos12-1 --setting trim_software_update=true --setting ssh_usb_only=true
.venv/bin/python refract.py --device j81 slots set macos12-1 --setting trim_find_my=   # 去掉覆盖，回到端口默认值
```

改了开关以后：

- 还没装的系统：照常 install 即可。
- 已装的系统：记录标上"待 patch-rootfs"（`settings_pending_rootfs`），启动包标为过期。设备上的文件要重跑 `refract.py patch-rootfs --system <编号>`（只重跑声明了开关、且开关值变了的补丁：rootfs 补丁的断点里带着开关值）再 `build`（TrustCache 的指纹也带着开关值）才生效，**不用重装、不清数据**。
- 只改记录不跑 patch-rootfs 就直接 `build`/`boot`：refract 会警告。启动包按新开关重建 TrustCache，系统卷上的文件却还是旧的：开关不生效，关掉的程序（如温控、按键代理）还在盘上却不在 TrustCache 里、起不来。所以一定先 patch-rootfs。
- **蓝牙串口**：bluetoothd 的 launchd 项包了一层 `/bin/sh`，每次启动 bluetoothd 前先等 `/dev/uart.bluetooth` 出现、建软链接 `/dev/cu.BLTH`、把节点改成 root 独占（0600），再 exec bluetoothd；不再用单独的 `com.refract.bluetooth-uart` 守护进程。波特率仍是 115200，UART 睡眠仍关闭。上机核对：`ls -l /dev/uart.bluetooth /dev/cu.BLTH` 应为 `crw-------  1 root  wheel … /dev/uart.bluetooth` 和 `/dev/cu.BLTH -> /dev/uart.bluetooth`；`sudo launchctl kickstart -k system/com.apple.bluetoothd` 后蓝牙键盘仍能重连。

## 内存（2 GB）

- **后台分析**：照片/媒体分析（mediaanalysisd、photoanalysisd）因 GPU 卡死风险关闭，见 `ipados.py` 的 `disable_background_gpu_analysis`；pmset 默认值不动。

## OpenGL

- **默认走 GPU**：DSC 补丁 `gl_renderer`（libGFXShared 读不到 IOGLBundleName 时改用 AppleMetalOpenGLRenderer，让 OpenGL 借 Metal 走 GPU）在 j81 上默认打。早先 Photo Booth 拍照、QuickTime 录像会让 GPU 固件报 firmware-detected lockup、进程被内核终止，所以关过一阵；原因是多重采样附件推迟决定 store action（见下），改掉后 Photo Booth 拍照、录像和 QuickTime 录像都没有再卡（原因是在 Photo Booth 上查的，QuickTime 当时的卡死没有单独复现）。只在一台 iPad Air 2 上长期用过。要退回软件渲染（慢，占 CPU）：在 `ports/ipad5.py` 的 `dsc_patches` 里注释掉那一行，删掉构建目录里的 `macos-userland.json`，再重新构建并重装 rootfs。本节其余的 GL 垫片（`gl_window_shim`、`glvm_relay`）只在打了 `gl_renderer` 时起作用。
- **GLES 没有的管线状态**：iPadOS 的 GL 插件不接收 alpha test、用户裁剪面、点的大小，由中继 `glvm_relay.c` 补进生成的 AIR（值由渲染器接在程序常量后面送来）。没补时 alpha test 与裁剪面不起作用，点不显示或变成随机大小的白块（A8X 上点的大小只能由顶点函数给）。对照 Mac 上机测了 40 种组合：33 种逐像素统计一致，6 种边缘差 1–5 个像素，点与裁剪面同时用时裁法不同。Metal 会缓存编好的着色器：更新中继后要删掉 `$(getconf DARWIN_USER_CACHE_DIR)` 下各程序的 `com.apple.metal*`，否则旧结果还在。
- **打了 `gl_renderer` 时，`agx_shim.c` 补上的几处**（A8X 或 iPadOS 编译器与 macOS 渲染器对不上）：
  - 多重采样附件推迟决定 store action 会卡死 GPU（上面说的 Photo Booth 拍照就是这个），改为一开始就保存；
  - 多重采样颜色附件的 StoreAndMultisampleResolve（要 Apple3 起才有）会让 GPU 随机卡死，拆成“保留样本”和“载入后解析”两趟。Safari 的 WebGL 一开抗锯齿加阴影就卡 5 秒，拆开后 three.js 场景（200 个物体、阴影）从约 3 帧/秒到约 50 帧/秒，22 秒内没有卡死；两个颜色附件时原来解析出来全黑，现在与 Mac 相符（误差在边缘像素的舍入）；
  - iPadOS 编译器给出的管线反射里，uniform block 和固定管线、ARB 程序的 uniform 缓冲没有名字，渲染器不绑，画面丢失（旧式 OpenGL 一用矩阵就什么都画不出来）；补上名字；
  - `glGenerateMipmap` 走到渲染器里没有实现的 CPU 路径而 abort；改走 GPU；
  - `glDrawElementsBaseVertex` 等带 base 的画法驱动会抛异常；第三方程序里平移顶点缓冲偏移来画（`agx_base_draw.c`），系统程序和自己读 `gl_VertexID` 的着色器把 baseVertex 加进索引来画；从源码编译、自己读 `instance_id` / `vertex_id` 的 Metal 着色器在编译前加一个 base 参数（`agx_base_source.c`，wgpu、MoltenVK 等都这样编译）；预编译的 metallib 不支持；
  - S3TC/RGTC 压缩纹理：A8X 硬件没有，建纹理时换成不压缩的格式，上传时在 CPU 上解码（`agx_bc.c`），画面与 Mac 一致，显存占 2–8 倍；`gl_window_shim.m` 给渲染器补上块大小（iPadOS 的 Metal 答 0，渲染器会写出界）；
  - 立方体贴图（天空盒、反射）：没开 `GL_TEXTURE_CUBE_MAP_SEAMLESS` 时六个面全错，改为一律无缝采样（`GLD_FORCE_SEAMLESS_CUBEMAP`）。
  - 几何着色器、变换反馈：iPadOS 的编译器编不了，退回 CPU 处理顶点。原来几何着色器会崩（一次设 16 个 viewport，驱动写出界），不崩之后又画到屏幕外，变换反馈要先等 30 多秒；三处都修了，画面与 Mac 一致，但顶点多时慢。
  - 压缩纹理读回（`glGetCompressedTexImage`）：OpenGL 程序上传时留一份原来的块（平时没人碰，可以换出），读回逐字节相同；
  - `glVertexAttribDivisor` 大于 1（Metal 的 `stepRate`）：驱动取错地址，整个命令缓冲作废，纯 Metal 也一样。第三方程序里建管线时改成 1，画之前在 CPU 上把数据展开（`agx_base_draw.c`，每次绘制约 0.05 毫秒）；
  - 平滑点、平滑线（`GL_POINT_SMOOTH`、`GL_LINE_SMOOTH`）、虚线（`glLineStipple`）、多边形点画（`glPolygonStipple`）：`glvm_relay.c` 在片元里算覆盖率、按图案丢掉像素；
  - 窗口里 `gl_FragCoord` 的 y 和 `dFdy` 的正负是反的（离屏没有这个问题）：`glvm_relay.c` 翻过来；
  - 渲染器在 CPU 上处理顶点时（虚线、几何着色器、变换反馈、线框）给的是窗口坐标：`glvm_relay.c` 换回裁剪坐标，与 Mac 的驱动一样。早先的做法是关掉 GPU 的视口变换，窗口里会上下颠倒；
  - 以上三项在 Mac 上用同一份着色器和原生结果逐像素比过：点只差最外一圈（Mac 会切掉一点），虚线有约 3% 的像素错开 1 格，其余一致。没有上机验证；
  - `gl_PointCoord` 的方向：驱动不看 `pointCoordYFlipEnabled`，窗口里的点精灵上下颠倒，`GL_POINT_SPRITE_COORD_ORIGIN` 也不起作用；由 `glvm_relay.c` 改着色器，窗口里画点换用另一份管线（`agx_shim.c`）。
- 单缓冲的程序（如 Flurry 屏保）只调 `glFlush`：`gl_window_shim` 在命令缓冲末尾把画面拷到另一块表面再显示。不能直接显示渲染器那一块：它每次 flush 都要等那块不再显示，会永远等下去。
- **自检**：`tools/debug/gl_selftest/build.sh` 编出 `build/gl_selftest`，拷到 iPad 上在登录用户的终端里跑。每个用例用软件渲染和 GPU 各画一遍、逐点比较，图片存 `/tmp/refract-gl-selftest`。A8X 上 macOS 自带的软件渲染器自己会画错，所以报“不通过”时把图片取回 Mac，用 `tools/debug/gl_selftest/compare.py <图片目录>` 拿 Mac 的软件渲染当参考再比。`--trace` 打印 OpenGL 发给 Metal 的调用。
- 比 Mac 慢的：线框和点模式（`glPolygonMode`）、几何着色器、变换反馈的顶点由 CPU 处理，画面与 Mac 一致；`stepRate` 大于 1 的展开只在第三方程序里启用，实例数据在 CPU 读不到的缓冲里时那次不画。
- 改过 `glvm_relay.c` 之后，编过的着色器仍从用户的 Metal 缓存（`$(getconf DARWIN_USER_CACHE_DIR)/com.apple.metal`）里取：要看到新结果先把它移走，系统会重建。
- 之前构建时打过 `gl_renderer` 的：增量构建只会在已打过的缓存上补打，不会撤掉已打的补丁。要去掉它，先删掉构建目录里的 `macos-userland.json`，让用户态改写层从原版整套重做，再重装 rootfs。

## 摄像头

分层仿 Mac 的 H13：DAL 插件 `AppleH6CameraInterface.plugin`（`camera_plugin.c`，跑在用摄像头的 App 里）经 XPC 找守护进程 `appleh6camerad`（`appleh6camerad.m`，借用服务名 `com.apple.appleh13camerad`），守护进程加载 iOS 15 的 `H6ISP.mediacapture`，帧以 IOSurface 发给插件。实现与构建见 `rootfs/camera.py`。

- **方向**：后置传感器与前置差 180°。守护进程读 `refract-rotate` 发布的 `com.refract.display-rotation`（低 16 位是 DT 风格角度 `(360-R)%360`，与触摸插件同一换算；代理还没发布时读 DT `/chosen display-rotation`），只认两个横屏：R=90（Home 键在左，开机默认）时只转后置，R=270（Home 键在右）时只转前置；竖屏（`AllowPortrait`）沿用上一个横屏的判断，不做 90° 旋转。转屏后下一帧就按新方向出。画面不做镜像：Photo Booth、FaceTime 的预览镜像由 App 自己做，录下来的文件保持不镜像。所以后置的预览在这些 App 里也是左右反的（Mac 的 App 都当摄像头朝着用户）；存下来的文件是否镜像看 App（Photo Booth 有"编辑 → 自动翻转新项目"），插件和守护进程送出的帧本身不镜像。插件给前置报 `kCMIODevicePropertyLocationBuiltInDisplay`，后置报 `…ExternalDevice`；CMIO 没有"后置"这个位置，改不了 App 的预览镜像。上机发现两颗方向整体反了时：`sudo defaults write /Library/Preferences/com.refract.camera RotationInvert -bool YES`，下次从停止状态开流时生效。
- **拍照、录像与 OpenGL**：Photo Booth 拍照、QuickTime 录像会用到 OpenGL，默认走 GPU。以前这两个操作会让 GPU 固件报 firmware-detected lockup，修掉多重采样那处之后没有再出现（见“OpenGL”一节）。
- **默认格式**：插件默认选不超过 1920×1080 的最大格式（同尺寸优先最高帧率不低于 30 里最低的那档），更大的格式仍可在 App 里选。要转 180° 的那颗每帧都在 CPU 上转（vImage），格式越大越费电。
- **两颗不能同时开**（A8X 的 ISP 限制）：后开的优先。被停的那颗的 App 画面冻住（插件收到 `paused`），后开的那颗没人用了，守护进程按被停那颗最后一次的格式和帧率重新开流（`resumed`），冻住的画面自动恢复；恢复失败时插件把流标成停止（`stopped`）。
- **多个 App 同时用同一颗**：格式由先开的 App 定。另一个 App 要求不同格式时，开流返回 `kCMIODevicePermissionsError`（`!hog`），不会在别人录像时改分辨率；格式相同则共享画面。帧率是整颗摄像头共用的，最后一次设置生效（按格式自身的范围夹取，上限 120）。
- **限流**：每个 App 最多 2 帧没有回执，App 卡住时守护进程对它丢帧（也不再为它做旋转），XPC 队列不会无限堆积。
- **转 180° 用 CPU**：试过改用 Metal 计算着色器转，不划算，没有采用：1080p 连续 240 帧，A8X 上 GPU 路径每帧占 CPU 2.89 毫秒、历时 4.56 毫秒，vImage 是 1.35 和 0.86 毫秒（包纹理、提交命令缓冲的开销比省下的多；含测试程序轮询的少量开销）。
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
## 扬声器：音量与安全

**音量在数字信号上做。** 功放（MAX98721）的增益只有 -6..+9 dB、1 dB 一档，拿它当系统音量，最小一格仍然很响。现在跟 Apple Silicon Mac 一样：`kc.audio_controls` 给内核的 Speaker 设备标 `is private`，HAL 不直接用它，由 macOS 自带的 `MacAudio.driver` 接管，音量是 DSP 里的参数（-63.5..0 dB），系统里显示为"iPad Air 2 扬声器"。调音由 `rootfs.speaker_dsp` 在 macOS 的 Generic 配置上改（改了什么、为什么见 `rootfs/speaker_dsp.py`）。耳机口走 Codec，不受影响。

**内核和调音要一起更新**：已装的系统先跑 `patch-rootfs`，再 `build`、`boot`。只换内核的话 `MacAudio.driver` 找不到能用的配置，喇叭没有声音（`build` 会警告）；只换调音没有影响。

上机核对：

```sh
ioreg -lw0 -r -n Speaker | grep "is private"           # Yes
log show --last 10m --predicate 'process == "coreaudiod" AND senderImagePath CONTAINS "MacAudio"'   # 不应有 "DSP configuration failed"
```

**安全**：iPadOS 用功放回采的电压/电流做扬声器保护（调音 EQ、限幅、振膜行程与温度模型）；macOS 下回采没有接，只跑不看回采的那一半（见下面的“扬声器保护插件”）。为降低损坏喇叭的风险：功放增益固定在 **0x10**（出厂 0x16，约低 6 dB），DSP 再降 3 dB，并切掉 200 Hz 以下。功放驱动每次上电都直接按设备树的 `speaker-config` 写增益，所以在设备树里改（`dt/speaker_safety.py`），第一次上电就是 0x10；内核代码不再改增益。数据和 J81 出厂值不符时 `build` 报错停下，不会做出增益是 0x16 的启动包。**改过后要重新 `build`**。上机核对：`ioreg -l -w0 | grep speaker-config` 应是 `d110…d110…`（两颗功放的第 2 字节都是 `10`），音量怎么调都不变。外放时避免长时间满音量播放重低音。

**扬声器保护插件**（开关 `speaker_protection`，默认开；已上机：左右都出声，满音量不破音，日志里没有参数报错，限幅效果只凭听感，没有单独量过）：在 DSP 图的最后接上 macOS 自带的 `aufx spp3`（Apple Silicon Mac 也用它），参数用 iPadOS 15.8.8 里 J81 自己的 `j81-aufx-spp3-appl.plist`，构建时从用户自己的 IPSW 读，sha256 对不上就报错停下。插件按模型估算振膜位移（上限 0.35 mm）和音圈温度，超了就压低音量。只做开环：没有真实的电压、电流，喇叭个体差异、环境温度高时估不准。它不代替上面三项，功放增益、-3 dB、200 Hz 高通都保留。

- 参数缺失或版本不对时插件固定衰减 20 dB；插件找不到或图建不起来时没有声音。都不会直通。
- 参数里的 `ag`（10.3，满幅对应的喇叭峰值电压）看起来是按出厂增益 0x16 定的，这一点是推断。现在增益是 0x10，实际电压更低，插件会压得偏早。
- **更新已装的系统**：先 `sudo refract.py patch-rootfs --system <编号>`，再 `build`、`boot`，不用重装、不清数据。新加的都是数据文件，但启动包的指纹里带着开关值，所以要再 `build` 一次。
- **退回没有插件的调音**：`refract.py slots set <编号> --setting speaker_protection=false`，同样 `patch-rootfs`、`build`、`boot`。图、均衡和数据库恢复成接插件之前的内容，新加的两个文件会删掉。

不出声的试算（`tools/debug/spp3_check`，`build.sh` 在 Mac 上编译）：

- `spp3_check` 只试插件：限幅曲线、参数出错时的衰减、温度模型、耗时、日志，和 Mac 上的对照表比；
- `graph_check` 试整张图：用 `graph_files.py` 从原版文件生成的目录。12.6 上没有离线渲染的接口，只核对图能不能建起来、参数设没设上；渲染结果在 Mac 上用同一份 12.6 插件看。

两个都通过之后才外放，从小音量开始。上机核对：

```sh
log show --last 10m --info --predicate 'senderImagePath CONTAINS "AudioDSP" AND eventMessage CONTAINS "Essential plist parsing"'   # 应为空；有就是参数没设上，正在固定衰减 20 dB
log show --last 10m --info --predicate 'senderImagePath CONTAINS "AudioDSP" AND eventMessage CONTAINS "plist"'                     # 其他参数报错
```

## 内存（2 GB）

内核是 iPadOS 的，带 jetsam：可用内存低于水位线时按档位从低到高杀进程（Mac 的内核没有这一步，所以 macOS 自带的表放在这里不合适）。

- **jetsam 表**（`rootfs.jetsam`）：以 macOS 自带的 `com.apple.jetsamproperties.Mac.plist` 为底，只抬档位、不降。launchd 遇到两份 jetsamproperties 会报错，所以只改原来那一份。档位（0–21）：

  | 档位 | 进程 |
  | --- | --- |
  | 19 | WindowServer、hidd、watchdogd、`com.refract.trackpadd`（触摸）、`com.refract.osk` 与 `com.refract.osk-login`（桌面和登录窗口的屏幕键盘） |
  | 18 | loginwindow、configd、logd、runningboardd、coreservicesd、opendirectoryd、securityd、UserEventAgent、diskarbitrationd、fseventsd、powerd、kernelmanagerd、driverkitd、keybagd、cfprefsd、distnoted、trustd、tccd、sandboxd、launchservicesd（记着最前面的 App，被杀后菜单栏消失）、notifyd、lsd、pboard、UserEventAgent-Aqua、用户会话的 distnoted、`com.refract.osk-grant`、`com.refract.sshd`、`com.refract.console` |
  | 12 | coreaudiod、bluetoothd（蓝牙键盘）、airportd、mDNSResponder、oscard、`com.refract.rotate`、`com.refract.autobrightness` |
  | 11 | Dock、SystemUIServer、控制中心、通知中心、Finder（表里同时写 `com.apple.finder` 和 `com.apple.Finder`，launchd 按哪个查都一样） |
  | 1 | App（原表的默认值），以及系统设置的面板（`*.remoteservice`）和各种 ViewService |
  | 其余 | 原表的默认值（多数是 0），比 App 低，内存紧张时先被杀，用到时由 launchd 再拉起 |

  底表若是 0–210 刻度（macOS 13 起），整表按 ÷10 折回内核的 0–21。不经 launchd 起的进程（终端里跑的命令等）在内核默认档 18。
- **单进程内存上限**：表项里的键是 `Active/Inactive` × `Soft/Hard` `MemoryLimit`（MB）。Soft 不致命：超了只记一次 EXC_RESOURCE，进程照常跑，但内存紧张时 iOS 内核会先杀超了自己上限的进程（highwater，不看档位），launchd 再拉起；Hard 一超就杀。表里没写上限或写 -1 的进程落到 `max_task_pmem=1024` 这个系统级上限，**它是致命的**：超过 1 GB 立即被杀（macOS 自带的表里 WindowServer 就是 -1，在 Mac 内核上等于不限）。所以 WindowServer、hidd、loginwindow、watchdogd、`com.refract.trackpadd`、`com.refract.osk`、`com.refract.osk-login` 另写 1536 MB 的软上限（Active、Inactive 都写，去掉同一项的 Hard 键；原表更大时保留），其余进程的上限沿用原表，失控的普通进程仍在 1 GB 处被杀。
  系统设置的面板和各种 ViewService 是单独的 XPC 服务，把画面嵌进主程序窗口。原表只给它们 15 MB 软上限，一打开就超，内存紧张时最先被杀，面板变成一片白（“桌面与屏幕保护程序”用到 160 MB）；改成 300 MB，与系统设置主程序相同。新表已在设备上核对过；那次面板仍然变白，但同时有另一个崩溃（着色器编译服务共享的代码被代码签名检查拦下），单看这一处的效果还没有上机验证。
  上机核对：`launchctl print system/com.apple.WindowServer | grep -i jetsam`（应为 `jetsam priority = 19` 和 `jetsam memory limit (active, soft) = 1536 MB`，没有 `hard`）、`launchctl print gui/501/com.refract.osk | grep -i jetsam`、`launchctl print system/com.apple.watchdogd | grep -i jetsam`；被杀的记录看 `log show --last 1h --predicate 'eventMessage CONTAINS "memorystatus"'`。
- **交换文件**（`vm_compressor=4` + `com.refract.swapfile-prefix`）：iOS 内核默认把交换文件建在 `/private/var/vm`（Data 卷），开机任务等 VM 卷挂上后把 `vm.swapfileprefix` 改成 `/System/Volumes/VM/swapfile`。VM 卷 2 分钟内没挂上就以非零退出，launchd 60 秒后重跑，直到设成功；本次开机还没用过交换（`vm.swapusage` 的 total 为 0）时顺手清掉上次残留的 swapfile。结果写统一日志和 `/private/var/log/refract-swap.log`。
  上机核对：`sysctl vm.swapfileprefix vm.swapusage`、`ls -l /System/Volumes/VM`、`log show --last boot --predicate 'senderImagePath CONTAINS "logger" AND eventMessage CONTAINS "swapfileprefix"'`。交换文件每个 128 MB，上限 32 个（`kc.swap_files`）；16 GB 机型要留意剩余空间（`df -h /System/Volumes/VM`），APFS 容器满了内核不再建新的交换文件，接着就是 jetsam 杀进程。
- **Hardware 卷**：`com.refract.hardware-volume` 改为常驻的 `refract-hwvol`，阻塞在 kqueue 的文件系统挂载/卸载事件上，diskarbitrationd 卸掉 Hardware 卷就重挂；不再每 3 秒跑一次 `mount | grep`。上机核对：`mount | grep Hardware`、`log show --predicate 'subsystem == "com.refract.hwvol"'`。

## 温控

- 现状：macOS 12 的 thermalmonitord 只有 Mac 机型的模型（"no thermal model for device"），J81 上没有持续温控；兜底只有 SoC 自己的 dietempctl（设备树 `loop-release-temp` 80 ℃）和 tempsensor 的 `alarm-temp` 100 ℃。长时间高负载会一直跑满，直到硬件保护。
- 电量计插件要的 `OSThermalNotificationCurrentLevel`（`gasgauge_compat.c`）不再恒报 Normal：先读 iOS 的 `com.apple.system.thermalstatus`，没人写时按 macOS 的 `com.apple.system.thermalpressurelevel` 换算，都没人写时仍是 Normal。上机核对：`notifyutil -g com.apple.system.thermalpressurelevel`（空闲时应为 0）。
- **j81 已开启，但目前实际什么都不装**（补丁本身默认关）：`ports/ipad5.py` 写了 `"ios_thermalmonitord": True`，`rootfs.thermal` 想把 iPadOS 15.8.8 自带 J81 温控模型的 thermalmonitord 整个搬来顶替 macOS 版（模型与标定都在 Apple 的二进制里）。构建时逐条检查它的依赖在 macOS 上是否存在，缺就不装。21G115 上它依赖的 `Celestial`、`MobileWiFi`、`AppleBasebandManager` 三个框架都没有，所以一次真实构建的日志里是"ios_thermalmonitord：macOS 缺 …"，设备上仍是 macOS 版，**J81 现在仍然没有持续温控**。要让它真正生效，得先补上这三个依赖（移植或桩库），或者改掉 thermalmonitord 对它们的依赖，这一步还没做。下面的观察项和风险是给依赖补齐以后用的：它会直接控制 CPU/GPU 性能上限和背光上限，读不到传感器时可能保守降频。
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
- **关掉**：`ports/ipad5.py` 改成 `"ios_thermalmonitord": False`，或只改这个系统的记录：`refract.py slots set <编号> --setting ios_thermalmonitord=false`；然后 `refract.py patch-rootfs --system <编号>`、`refract.py build --system <编号>`（TrustCache 跟着变）再启动。设备上换回 macOS 原版的 thermalmonitord 与 launchd 配置，不用重装、不清数据。
## Apple 的可下载资源与内部版标志

桌面图片、字体、词典、语音等的目录由 `mobileassetd` 取，它只看 `csr_check(APPLE_INTERNAL)`：放开这一位就去 `basejumper.apple.com` 取，列表一直为空。内核 csrctl 和 kext 桩现在报 `0xfef`（不含这一位），不再写 `MobileAssetServerURL-…`（未上机）。早先装的系统里那份 `/Library/Preferences/com.apple.MobileAsset.plist` 指向的就是公开地址，可留可删。

同一位也让 `securityd`、`appstored`、`cloudconfigurationd` 等走内部版分支，一并恢复成普通系统。代价：`log config --mode private_data:on` 用不了；要看日志里的 `<private>`，装带 `com.apple.system.logging` / `Enable-Private-Data` 的描述文件（未试）。

## 亮度、环境光、夜览

- 手动亮度：滑块经 CoreBrightness → SkyLight → IOMobileFramebuffer 写背光（`dt.backlight_force_control`）。设备树 `/backlight` 的 Lmin/Lmid/Lmax 为 4/140/400 nits。
- 亮度下限（`rootfs.autobrightness`，默认开，端口配置 `brightness_floor`）：Mac 上滑块拉到 0 背光会关掉，iPad 没有亮度键，黑屏后找不回滑块。LaunchAgent `com.refract.autobrightness`（`refract-autobrightnessd`）监听亮度变化通知，低于下限（约 4 nits，与面板 DT 的最低亮度一致：有线性亮度接口时按 `FloorNits / LmaxProduct`；没有时滑块 0.05）就拉回。代理自己刚设过亮度时也照样检查（两次拉回至少隔 0.2 秒，忽略窗口结束时再补查一次）；系统睡眠、显示器睡眠时不拉，唤醒后等 2 秒（系统恢复亮度）再补查；用户 10 秒没有任何输入时判定为系统在睡眠前变暗，不拉，等用户重新操作、再过 1 秒仍低于下限才拉回。可调：`sudo defaults write /Library/Preferences/com.refract.autobrightness FloorNits -float 4`（或 `FloorSlider`），然后 `launchctl kickstart -k gui/501/com.refract.autobrightness`。
- 自动亮度：上机日志里 WindowServer 的 `commitBrightness` 带 `ambient`/`filtered ambient` 读数，system_profiler 显示"Automatically Adjust Brightness: Yes"，CoreBrightness 自己的自动亮度可能已经在工作，**未确认**（要看环境光变化时 ambient 是否跟着变）。核对：`log stream --predicate 'process == "WindowServer" AND eventMessage CONTAINS "commitBrightness"'`，遮住/照亮屏幕上方的传感器。
- 后备的自动亮度（默认关，端口配置 `"auto_brightness": True` 或 `defaults write … Auto -bool YES`）：同一个代理按环境光（HID 0xff00/4，1 秒一笔，事件驱动）调滑块；对数照度上指数平滑（变亮、变暗都是 10 秒）、±15% 迟滞，曲线 `0.15 + 0.25·log10(lux+1)` 加用户偏移（拖滑块时自动记下：只记 2 秒内有过输入、且不是代理自己设的、不是唤醒或变暗后系统恢复的变化），夹在 [下限, 1]。新目标不直接跳过去，而是约 30 Hz 渐变：缓入缓出，时长按距离 1.5～3 秒；渐变途中来了新目标就从当前值、带着当前速度改道，不回旧起点；渐变的每一步都算代理自己设的，不会被学成偏移；渐变途中拖滑块（读数离开代理最近写下的值）立刻停下，以用户的值为准并记下偏移；要拉回下限、熄屏、睡眠、CoreBrightness 自动亮度打开时也停。系统或显示器睡眠时不收环境光事件，唤醒后重新取样，等 2 秒（系统恢复亮度）后用 0.8 秒的快速渐变做第一次调整。CoreBrightness 的自动亮度开着时它让路；没有环境光传感器时只做下限。日志：`log show --predicate 'subsystem == "com.refract.autobrightness"'`。
- 夜览（Night Shift）：未验证。CoreBrightness 的 `CBBlueLightClient` 要求显示器支持，系统偏好设置"显示器"里有没有"夜览"标签页就是结论。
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
  | `com.refract.quitlast` | `Enabled`（NO）、`Exclude`（bundle id 数组）：关掉最后一个窗口就请应用退出（最小化、在别的空间里的窗口算还开着，访达除外），也在 `refract-homed` 里；改完 `notifyutil -p com.refract.quitlast.config` |

- 端口配置里写 `"hardware_buttons": False` 可以不装（重装 rootfs 时删掉旧代理）。
- 上机核对：

```sh
/usr/libexec/refract-homed --list            # 带 * 的一行是 AppleM68Buttons，应能在 HID 事件系统里找到
defaults write com.refract.homebutton Debug -bool YES
log stream --predicate 'subsystem == "com.refract.homed"'   # 按 Home 应记"页 0xc 用途 0x40"，电源键记"用途 0x30"
launchctl print gui/$UID/com.refract.homed | grep -E 'state|pid'
```
## 转屏与触摸

自动旋转默认只在两个横屏方向之间切换，竖着拿时保持当前横屏方向；转屏时整屏先淡入黑色（180 ms），在黑屏下由 SkyLight 重配置显示器，等新角度发布（重配置结束后 0.25 s，屏幕键盘与各应用已重新布局）再淡出（250 ms），视频等内容在黑色下照常播放。开始变黑时就发布"转屏中"，变暗期间的点按会被丢弃；整个黑屏阶段最长 2.4 s，到期无论 SkyLight 是否完成都会恢复画面。锁屏界面上遮罩放进锁屏层级的空间，放不进去时直接切换。"减少动态效果"打开时淡入淡出缩短到 80/120 ms；系统 1 分钟平均负载超过 CPU 核数的 2 倍时缩短到 100/140 ms。淡入淡出由 Core Animation 驱动（动黑色图层的不透明度），不依赖 `refract-rotate` 主线程逐帧推进；遮罩窗口不声明为不透明，不会让下面的窗口变成"被遮挡"。

偏好在 `com.refract.rotate` 域（用户域优先；全局用 `sudo defaults write /Library/Preferences/com.refract.rotate …`）：`AllowPortrait`（默认 NO，设为 YES 后四个方向都转）、`FadeEnabled`（默认 YES）、`FadeOutMs`（默认 180，0–400）、`FadeInMs`（默认 250，0–1000）。数值要用 `-int` 写入，无效值按默认值处理。改完执行 `notifyutil -p com.refract.rotate.config` 立即生效；`FadeEnabled` 从 NO 改为 YES 需要重启代理（`launchctl kickstart -k gui/$UID/com.refract.rotate`）。

触摸（WindowServer 里的 `touch_plugin.c`）：单指落下时指针移到手指处，单指当鼠标用：移动即左键拖拽，从按下的位置开始（拖窗口、在桌面上拉选择框、选字、拖文件）；没有移动就松手是左键单击，按住不动超过 `LongPress`（0.7 s）再松手是右键（`LongPressRightClick` 可关）。滚动用双指：双指平移是带阶段的精确滚动，内容跟着手指走，甩动有惯性；双指轻点是右键；捏合发 macOS 原生的放大（magnify）手势，和触控板捏合一样（`PinchEnabled`、`PinchThreshold`、`PinchAxis`）。滚动增益是 `ScrollSpeed`（默认 0.1，范围 0.01–8，像鼠标的 DPI：手指移动 1 pt 发出的滚动量）。理论上 1 就是内容贴着手指走，但 21G115 上机实测 1 时手指划一点内容就走很远，0.25 仍偏快，应用那一层还有放大，原因没查清，所以默认取 0.1。惯性只在抬手时手指速度超过 `MomentumMinVelocity`（默认 300 pt/s，按手指速度算，不随 `ScrollSpeed` 变）时才有。插件的服务声明 `HIDSupportsScrollAcceleration` = NO，macOS 不再把触摸滚动当滚轮加速，“鼠标”偏好设置页的滚动速度（`com.apple.scrollwheel.scaling`）只影响真鼠标的滚轮。方向默认是内容跟着手指走，并按"自然滚动"偏好补偿，上机方向反了时把 `ScrollInvert` 设为 YES。`OneFingerScroll` 设为 YES 时改成另一套单指手势：在 `HoldToDragDelay`（0.4 s）之内移动超过 `TapSlop`（10 pt）是滚动，先按住不动满 0.4 s 再移动才是左键拖拽，从屏幕边缘握持带（`EdgeBand`）落下的单指移动不滚动；上机时"按住再拖"不够可靠，拉选择框、拖窗口常被滚动吃掉，所以默认关。`HoldToDrag` 大于 0 时不动按住即按左键。计时一律用 HID 事件自带的时间戳，系统卡顿不会把点按变成拖动。参数与校准在 `/Library/Preferences/com.refract.touch.plist`（须 root 所有、不可被他人写），改完 `notifyutil -p com.refract.touch.config`；`Debug` 设为 YES 时每个触点记一行日志，便于调参。

触摸方向以 WindowServer 自己的 Core Animation 显示方向为准（`CAWindowServerDisplay` 的 `orientation`），插件在自己的后台队列里读，读到的值同时发布给 `refract-rotate`（`com.refract.display-rotation.actual`）。这些 CA 方法没有文档说明可以跨线程调用，插件做了这些防护：显示器列表（`displays`）只在"安静期"枚举，也就是 `refract-rotate` 没有置"转屏中"、插件启动和代理上一次发布都已过去 1 s 以上，枚举时先复制一份再遍历；枚举到的显示对象 retain 住缓存起来，转屏中和刚发布过时只读这个对象的方向，不碰列表。读取没有改到 WindowServer 主队列上做，因为没有核实过它的主线程总会处理主队列。代理发布同一角度、又没有置"转屏中"时（代理重启、兜底核对、唤醒后角度没变），插件不再当作转屏，进行中的拖动、滚动不会被打断。

如果怀疑 WindowServer 崩溃与读方向有关，在 plist 里把 `UseWindowServerOrientation` 设为 NO（默认 YES），再执行 `notifyutil -p com.refract.touch.config`。之后插件不再调用任何 CA 方法，触摸改用 `refract-rotate` 发布的角度（代理自己退回 `CGDisplayRotation`），不用重新构建。缺点是新会话按用户显示偏好重配置时，`CGDisplayRotation` 偶尔会读错（见 `rotate.c` 开头的说明）。核对：`log show --last 5m --predicate 'subsystem == "com.refract.touch"' | grep -E 'WindowServer 屏幕方向|UseWindowServerOrientation'`。

插件用到的 `IOHIDEvent*` 函数都是私有导出，全部在载入时用 dlsym 解析，不做强导入。核心函数缺了任何一个，插件就不做代理，直接交出原生插件；可选的（阶段、事件标志）缺了只关掉对应功能，并记一行日志。

### Refract.app（设备上的设置）

`rootfs.settings_app`（开关 `settings_app`，默认开）在系统卷装 `/System/Applications/Refract.app` 和按需启动的 root 助手 `/usr/libexec/refract-settingsd`（`com.refract.settings`，空闲 20 秒退出）。首页两张卡片“平板”“电脑”一次设好一组值（不改熄屏时间），其余各页改的就是本文列出的偏好：屏幕键盘、触摸、Home 键与电源键、旋转、熄屏时间、SSH。“状态”页显示内存、交换、处理器、GPU、温度、电池的实时读数，并能导出去掉用户名、地址、编号的诊断文本。“关于”页可以全部恢复成第一次打开时的样子（SSH 除外）。源码在 `patches/system/macos12/rootfs/refract_app`，翻译在 `strings/*.strings`（键是英文原文，`core/test_settings_app.py` 检查各语言齐全）。

助手只收白名单里的键和取值，只应答占着控制台的管理员；改 SSH 每次都要输管理员密码。SSH 的选择写在 `/usr/local/etc/refract/ssh-mode`（`all`、`usb`、`off`），`sshd.sh` 启动时读；`off` 时另外停用 `com.refract.sshd`，要在 App 里或 ramdisk 上才能重新打开。

命令行：`Refract.app/Contents/MacOS/Refract --read`、`--set touch.ScrollSpeed 0.15`、`--profile tablet`、`--restore`、`--diagnostic`；`--capture 目录 [宽 高] -AppleLanguages "(de)"` 不开窗口把各页画成 PNG，并报告放不下的文字和要滚动的页。

屏幕键盘相关偏好（`com.refract.osk`，改完 `notifyutil -p com.refract.osk.config`）：`PasswordKeyboard` = `full`（默认，登录窗口和锁屏用贴底边的全键盘）或 `pad`（数字小键盘）；登录窗口读 `/Library/Preferences` 里的那份。`ButtonDrag` = `move`（默认）或 `scroll`（浮动按钮当摇杆滚动最前面的窗口，先按住 0.45 秒再拖是挪位置），`ButtonScrollSpeed` 调倍率。挪动按钮时屏幕下方出现 ✕，拖上去就藏起按钮（`LauncherMode` = `menubar`），从菜单栏图标打开键盘，右键菜单里可以叫回来。

### 窗口按钮触摸放大

窗口左上角的关闭、最小化、缩放三个按钮直径只有十几 pt，手指很难点准。`rootfs.winbuttons`（`rootfs/winbuttons.{m,py}`，端口配置 `window_button_targets`，默认开）装一个 LaunchAgent `com.refract.winbuttons`（`/usr/libexec/refract-winbuttons`，只在 Aqua 会话），用辅助功能 API 取**前台应用焦点窗口**这三个按钮的外接矩形，经 Darwin 通知 `com.refract.winbuttons` 发给触摸插件，插件把落在附近的点按吸到按钮上。按钮外观不变。吸附范围是按钮外接框向四周各外扩 `SnapRadius`（默认 8 pt，量到框的边），框下方更远处的工具栏、标签页不受影响。框在手指落下前必须已经 0.1 s 没变过，刚切换前台应用、刚移动窗口时这一下照原样点，不吸附。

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

补丁在 `patches/system/macos12`，通用的在 `patches/shared`。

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
- 设备记录里存了自定义值（`slots set --bootargs`、GUI）时，自定义值整体替换默认值，但 `bootargs_required` 里的必需项（`amfi_get_out_of_my_way=1`、`cs_enforcement_disable=1`、`IOUSBDeviceController-configuration=standardBringup`、`kernelmanagerd=1`、`ipc_control_port_options=0`、`vm_compressor=4`）缺了会自动补上，日志里会打出补了什么。自定义值里同一个键写了别的值（如 `vm_compressor=2`）时按用户的值，只打警告。
- 默认值改了以后，没存自定义值的系统下次 `build` 自动用新值；存了的要自己用 `slots set --bootargs` 改（必需项不用写）。
- 上机核对：`sysctl kern.bootargs`。

## 在线更新

拉了新代码以后，macOS 开着就能换系统文件，经 Wi-Fi 或 USB，不用进 ramdisk，不动用户数据：

```sh
python3 refract.py update --system <编号> --allow-experimental --host <iPad 的名字>.local         # 只比较，列出要换的
python3 refract.py update --system <编号> --allow-experimental --host <iPad 的名字>.local --yes   # 换上
python3 refract.py update --system <编号> --allow-experimental --host <iPad 的名字>.local --rollback
```

- 走 USB：`iproxy 2222 2222`，不写 `--host`。只认装系统时放进去的密钥，主机密钥也核对，连错设备会停下。
- 新文件先写到旁边、读回核对，再一次换上；旧文件留在设备的 `/.refract-update/<时间>/old`，`--rollback` 退回最近一次（只留最近一次的）。共享缓存只传变了的块。
- 换到一半断了（Wi-Fi 掉线、Mac 睡眠）：`--rollback` 退回的就是这一次，退完再更新。退回以后，更新前的文件仍在 TrustCache 里，`build` 过也不影响。
- 新打开的程序马上用新文件。共享缓存、一直开着的服务要重启后才用上：先 `build` 再 `boot`。只有内核、设备树、iBoot 变了的更新，也是 `build`、`boot`。
- `/Library`、`/private` 这些在 Data 上的文件，用户改过或删掉的保留并列出来；新版本才有的文件照常装上。
- 建钥匙包、设 firmlink、拷出厂数据这类只能在 ramdisk 里做的步骤，代码变了会停下，说明是哪个补丁：那次要用 `patch-rootfs`。
- `patch-rootfs` 做完会记下装了什么。以前装的没有这份记录：先重跑一次 `patch-rootfs`；或者核对过那些步骤的代码没变，加 `--adopt`。
- 实现在 `core/online.py`、`tools/refract-online.c`。换系统版本（12.6 → 别的）不行，要重装。

## 首次启动后检查

装完第一次进到桌面后按顺序过一遍，每项几分钟。命令在 iPad 的“终端”里跑，结果不对时看对应小节。

1. **NVRAM，第一次睡眠之前做**：短按电源键就会睡眠，先别碰。common 分区只有约 2 KB，写满后睡眠会 panic（见“Wi-Fi 与蓝牙”的 NVRAM 一条）。

   ```sh
   sudo nvram -p | cut -f1 | grep -E '(^|:)(Bluetooth|bluetooth|preferred-|fmm-|efi-|LocationServicesEnabled|prev-lang|lca_has_keyboard|IAS)'   # 应没有输出
   sudo nvram -p | awk -F'\t' '{print length($2), $1}' | sort -rn | head       # 不应有几百字节以上的陌生变量
   ```

   列出了东西就用 `sudo nvram -d <名字>` 逐个删；不要用 `sudo nvram -c`，会连 `boot-args`、`auto-boot` 一起清。
2. **启动参数**：`sysctl kern.bootargs` 应与“构建”一节的默认值（或自己存的值）一致。
3. **内存**：见“内存”一节。

   ```sh
   launchctl print system/com.apple.WindowServer | grep -i jetsam   # priority = 19，(active, soft) = 1536 MB，没有 hard
   sysctl vm.swapfileprefix vm.swapusage
   df -h /System/Volumes/VM                                         # 留意剩余空间，交换文件每个 128 MB
   ```
4. **蓝牙**：`ls -l /dev/uart.bluetooth /dev/cu.BLTH`，前者应为 `crw-------`、属主 root，后者是指向它的软链接。
5. **扬声器，放声音之前做**：`ioreg -lw0 -r -n Speaker | grep "is private"` 应为 `Yes`；再从小音量开始放（见“扬声器：音量与安全”）。
6. **触摸、键盘、按键**：点按、双指滚动、长按右键；屏幕键盘能弹出和收起；单击 Home 显示桌面；按住电源键 2 秒弹出关机对话框（点取消）。
7. **亮度**：滑块拉到最低，应自动回到很暗但看得见的程度，不黑屏。
8. **Touch ID**：先在“系统偏好设置 → 触控 ID”录一个指纹，没录之前拿不到解锁令牌。之后看 `sudo /usr/libexec/refract-kbtoken --status`：单系统应已开启，锁屏后可以用指纹解锁；双系统默认不开，锁屏只能用密码，属于预期，不要为了指纹解锁随手打开（见“风险与默认值”）。
9. **睡眠与唤醒**：以上都没问题再试。先保存手上的东西，短按电源键睡眠，过 1 分钟再按一次唤醒。

目前没有持续温控（见“温控”），不要长时间满载。关机或重新启动后要从 Mac 重新连线引导才能回到 macOS。

## 补丁要点

内核（`patches/system/macos12/kc`）：

- `kc.hw_model_identifier`：`hw.model` 报 `iPad5,3`。
- `kc.amfi_map_jit`：MAP_JIT 不再要求 iOS 的 `dynamic-codesigning`。
- `kc.amfi_xml_entitlements`：旧签名只有 XML 权限、没有 DER 的程序（例如 Geekbench 5.5.1），iPadOS 15 的 AMFI 原来一启动就杀（namespace EXEC，Bad Mach-O）。照 macOS 请 amfid 把 XML 转成 DER，权限照常生效；转不了时当作没有权限。已上机。
- `kc.spawn_disable_aslr`：`posix_spawn` 的 `_POSIX_SPAWN_DISABLE_ASLR`（0x100）照 macOS 生效（iOS 版 xnu 悄悄忽略），要求固定地址的程序和调试器用得到。只改 `posix_spawn` 里 12 条指令，不占代码洞；原来的 HIGH_BITS、DRIVER 两项不变，setuid 程序仍然随机化。已上机。
- `kc.multiple_jit`：一个进程可以有多个 MAP_JIT 区域（iOS 版 xnu 只许一个，第二次 `mmap(MAP_JIT)` 返回 EINVAL）。.NET 等会建多个 JIT 区域的 macOS 程序因此能启动，例如 osu!lazer 不再报 `Failed to create CoreCLR, HRESULT: 0x8007000E`。
- `kc.anon_exec`：没用 MAP_JIT 的匿名内存写好代码再 `mprotect` 成可执行，照 macOS 规则能执行（iPadOS 内核里第一次执行就被杀：CODESIGNING，Invalid Page）。LuaJIT 这样做，所以 IINA 一打开视频就退出。只放开带执行权限的匿名内存；文件映射的代码照旧验签。开了强化运行时的程序照 macOS 要有 `com.apple.security.cs.allow-unsigned-executable-memory`（或 `…disable-executable-page-protection`）权限，否则仍会被杀；按缺页所在的 map 判断，不看当前进程。已上机：IINA 能播放；五种签名的小程序与真正的 Mac 结果一致（强化运行时无权限的被杀）。
- `kc.jit_sharing`：MAP_JIT 区域可以经 `mach_make_memory_entry_64` 共享给别的进程，对方那份映射也保留 JIT 标记，能执行（iOS 版 xnu 一律返回 KERN_INVALID_ARGUMENT，上机用小程序核对过）。macOS 的 OpenGL 着色器编译服务 CVMServer 靠它把编好的代码交给程序；不打这个补丁它每次都失败，第二个要同一着色器的程序还会让它空指针崩溃，正在等它的程序（Grapher）跟着卡死。只放开共享、不保留标记的话，对方一访问就被代码签名检查杀掉（上机见过）。已上机：共享出去的代码能执行，Grapher 和“桌面与屏幕保护程序”面板都正常。只管带 `MAP_MEM_VM_SHARE` 做的内存条目（CVMServer 用的就是它）；不带的做出来没有 JIT 标记，映射后一访问仍会被杀。依赖 `kc.multiple_jit`（否则只有进程里第一个 JIT 区域带标记），会自动选上。共享来的映射不被 fork 出的子进程继承，与 iOS 上普通 JIT 区域相同。`vm_remap` 走同一处，也跟着放开（同 macOS）。
- `kc.swap_files`：交换文件上限 5 → 32 个（每个 128 MB，640 MB → 4 GB），按需创建，不用不占空间。已上机。
- `kc.swap_first`：内存紧张时先换出，压缩器到告警线或交换区用尽才叫醒 jetsam（照 macOS）；原来一判定“该换出”就杀进程，交换区用量还是 0。按可用页数触发的 jetsam 不动。已上机：测试程序约 110 MB/s 填内存，原来到 1050 MB 就被杀，现在是 2450 MB；超过约 2 GB 时系统服务仍会先于它被杀。
- `kc.vm_all_cpus`：回收内存的内核线程不再绑在一个核上，`vm_pageout_scan` 平时的优先级 4 → 91（照 macOS；xnu 在 CPU 不超过 3 个时才那样绑）。已上机：开 VS Code 时申请 1 MB 最长等 8.5 秒 → 0.5 秒以内。
- `kc.vm_max_address`：用户地址空间上限 63GB → 256GB（页表本身是 38-bit），`vm_map_exec` 保留表里的 GPU Carveout 384GB → 16GB；照 macOS 内核的同一张保留表和 `MACH_VM_MAX_ADDRESS` 站点改。另把建用户 map 时按内存取上限的那段改成直接取 256GB（macOS 同款）。已上机：开机正常，96GB+64GB 的大映射放得下，jsc 不需要 gigacage 补丁；nano zone 要固定高地址，38-bit 放不下，由 DSC 补丁 `nanozone` 默认不启用（等价 `MallocNanoZone=0`），不再预留也不再打印 abandoned。GPU 是否受影响待验证。
- `kc.volfs`：`/.vol/<卷号>/<文件号>[/路径]` 能打开（iOS 内核没编 CONFIG_VOLFS）。AppleFSCompression 写压缩文件时靠它，原来 `ditto --hfsCompression` 和 .pkg 安装会留下空文件却返回成功；以前装过的 .pkg（命令行工具、XProtect 数据）要重装一次。
- `kc.lse_emul`（`patches/lib/kernel/lse_emul.S`）：A8X 没有的指令交给内核陷入模拟，包括 LSE、CAS、RCPC2、DIT、FJCVTZS（JSC 的 JIT 运行时生成；系统库里静态的也不改写，换成 FCVTZS 在 |x| ≥ 2³¹ 时饱和，JS 会算错），以及 JIT 运行时生成的 `RETAB`、`BLRAA`、`PAC*`、`AUT*`。JIT 页用户态可写时，内核把指令原地换成原生指令。
- `kc.abort_recover`：LSE 模拟访问不带缓存的用户内存时，外部中止走恢复表，程序收到 SIGILL，不再整机 panic（原来普通程序一条指令就能触发）。已上机。
- `kc.kext_collection_type`：已加载 kext 的集合种类报 `Primary`，kernelmanagerd 才会收这些条目。
- `kc.nand_internal_icon`：内置磁盘取 `Internal.icns`。

用户态（`patches/system/macos12/rootfs`）：

- `lse_tramp.py`（DSC 补丁，排在最后）：系统库里 A8X 没有的 LSE/CAS/CASP 原子指令和 FP16 的 `FCMP(E) Hn`、`FMOV Hd,#imm`，原来每条都陷入 `kc.lse_emul`（约 450 ns），这里在构建时换成 `b 跳板`，跳板是原生 LDXR/STXR（LDXP/STXP、FCVT）代码，每次 5–40 ns。只处理基础库、界面、图形、音视频、网络、WebKit/JSC、Swift/SwiftUI、地图（VectorKit、GeoServices、UIKitCore）、符号化（CoreSymbolication）、音频驱动等（`WHITELIST`），不写死地址：在用户自己的缓存上找指令、做保守活跃性分析选临时寄存器（不够就保存在红区以下的栈上）、把跳板放进不属于任何节的全零区（大空闲区放不下的，再用 32 字节以上的对齐空隙）。实际换了多少处以每次构建的日志为准：`lse_tramp 放置：…` 一行分别给出 LSE/CAS/CASP 与 FP16 的"放下/找到"，并列出没放下最多的镜像；同样的数字写进 `macos-userland.json` 的 `dsc.patch_reports.lse_tramp`，任一类放下率低于 95% 时构建日志会警告（没放下的指令仍走内核模拟）。同形状的跳板除回跳外逐字相同。验证工具 `tools/debug/lse_check/`：`gen.py` 生成每种形状的测试并核对构建结果与计划逐字一致；`lse_check` 对照真指令（Apple Silicon Mac）或内核模拟（A8X）比较全部寄存器、NZCV、内存，并做多线程计数/加锁/CASP 双计数；`fp16_check` 另比较 v0–v31 与 FPSR。上机实测：内核模拟占用的 CPU 时间，空闲 49% → 0.6%，打开 App 时 26% → 0.4%，网页 25% → 0.2%；`pthread_mutex` 加解锁 900 → 81 ns，`CFRetain/Release` 约 1000 → 169 ns，信号量 920 → 55 ns；控制中心 74% → 41%（单核占用）。App 自己的二进制不在缓存里，仍由内核模拟。
- `kernelmanagerd.py`：只留 bundle id → 路径的查询，与 iPadOS 的 driverkitd 并存；`IOStorageFamily.kext` 的资源保留在系统卷里。
- `akd_identity.py`：akd 对 Apple ID 服务器报 `J81AP`（弱依赖 dylib，配置在 `/private/var/db/refract-akd-identity.plist`）。
- `apsd.py`：给 apsd 插弱依赖 `refract-apsid.dylib`（见"iPad 激活栈"）。
- 其余：`mobileactivationd.py`、`securityd.py`、`biometrickit.py`、`touchid_*.py`、`oobe_keyboard.py` 等。
