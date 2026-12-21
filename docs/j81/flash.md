# J81 · 一体化刷写脚本 `tools/flash.sh`

`tools/flash.sh` 把在 iPad Air 2（J81）上安装 macOS 12.6（目标 `j81-macos12`）的步骤串成一个可续跑的流程：主机准备、预检、建系统记录、构建、写盘、首次启动，以及首次启动后的检查清单。每一步实际调用的都是 `refract.py`，脚本自己不写设备；它负责按顺序调用、在写设备之前核对记录和打印计划、要求输入确认词、备份 `state/`，以及中断后从断点继续。

脚本只支持 `j81-macos12`。分区假设（原机 iPadOS 15 在 s1/s2）、IPSW、开关说明和 kbtoken 检查都是按这个目标写的；`--device` 给别的设备会直接拒绝。其他设备和系统请直接用 `refract.py`。

系统本身的功能、限制和已知问题见 [macos12.md](macos12.md)。

## 两种布局

| | `--layout single`（默认） | `--layout dual` |
|---|---|---|
| 装在哪里 | 覆盖 s1/s2（refract 默认的“覆盖 s1s2 安装”） | s1/s2 以外的一对分区（`--slices`，默认 6/7） |
| iPadOS | **永久清除**，连同全部数据 | 不动 |
| 开机 | 只能连线引导：每次都要进 DFU，再在 Mac 上 `refract boot` | 直接开机进 iPadOS；进 macOS 要连线引导 |
| Touch ID 解锁 | 可以（容器里只有这一个系统时 refract 自动开启 kbtoken） | 不可以（kbtoken 必须关闭，只能录入） |
| 已有的旧系统 | 用 `--old-system <编号>` 指定，`delete-old` 阶段先删掉 | 用 `--system <编号>` 指定要重装的那条；不给时自动选唯一一条 macos12 记录，没有就新建 |

**双系统与 issue #34。** `refract-kbtoken` 改设备包口令时调用 `_aks_change_secret`，会覆盖 SEP 里两个系统共用的口令存储，iPadOS 的口令和数据可能因此永久失效。所以双系统下 kbtoken 必须保持关闭（refract 在检测到双系统时默认不开启，脚本会在构建日志里核对这一点，发现开启就停下），iPadOS 里也不要设口令或 Touch ID。如果所用的 refract 检出还没有 kbtoken 的单/双系统判定（`touchid_enroll.kbtoken_policy`），脚本拒绝走双系统。

**单系统为什么先删旧系统、再覆盖 s1/s2：**

1. kbtoken 开不开在安装时决定：记录里还有别的系统就不开。先装后删的话，新系统装好时旧系统还在，kbtoken 不会开，删完还得重装。
2. 新记录的编号和卷名取最小空号、不重名的名称。旧系统还在时，新系统会叫 `macos12-2`、`macOS 12 (2)`，以后改不了。
3. 删完旧系统、覆盖之前，iPadOS 原样在 s1/s2 上，iPad 还能自己开机，中间任何一步失败都有退路。

单系统要求记录里除了新系统和 `--old-system` 指定的那条，没有任何别的系统；有的话预检会列出来并停下，先用 `refract.py slots delete` 处理。

## 开始之前

- **要留的数据现在就导出。** 单系统会清除 iPadOS 的全部数据；两种布局都会清除被重装的那个 macOS 里的数据。
- **不要用 Finder 恢复 iPad。** 恢复会让 refract 的记录、IM4M、donor 快照全部作废。只有决定彻底放弃 refract 时才这样做。
- 单系统覆盖 s1 以后，`state/` 里的 donor 快照和 IM4M 就是唯一的一份。脚本在 preflight、delete-old、wipe-install 前后都会把 `state/` 打包到备份目录，这些备份不要删。
- 用 USB-A 转 Lightning 线直连 Mac，不要经过 Hub。写盘过程中断线重发（`Broken pipe`）多时，换线、换口，全程不要碰线。
- Mac 接电源。脚本运行期间用 `caffeinate` 阻止睡眠。
- 可用磁盘空间至少 40 GB（少于 60 GB 会警告）。
- 进 DFU：关机状态下同时按住 Home 和电源 8 秒，松开电源、继续按住 Home 约 8 秒，屏幕保持全黑就是 DFU。出现苹果标志就是进了正常开机，重来。实在进不了，把 iPad 断电重启一次。

## 用法

在 Terminal.app 里以普通用户运行，不要加 sudo；需要 root 的 refract 步骤由脚本自己调用 sudo。

```sh
sh tools/flash.sh --dry-run                      # 先演练：打印计划和每一步的命令，不写设备、不改记录
sh tools/flash.sh                                # 交互：选布局、选开关，然后按顺序走完；已完成的阶段自动跳过
sh tools/flash.sh --only prepare --force         # 只做主机准备（不碰 iPad）
sh tools/flash.sh --layout single                # 不弹布局菜单（也不弹开关菜单），开关保持现状
sh tools/flash.sh --layout single --old-system macos12-1   # 单系统，先删掉已有的 macos12-1
sh tools/flash.sh --layout dual --slices 6/7     # 双系统，新建记录装在 s6/s7
sh tools/flash.sh --layout dual --system macos12-1          # 双系统，重装已有的 macos12-1
sh tools/flash.sh --layout single --settings trim_find_my=false,visual_defaults=true   # 非交互改开关
sh tools/flash.sh --list                         # 各阶段状态（没给 --layout 时两种布局都列）
sh tools/flash.sh --phase <阶段>                  # 从某个阶段继续（同 --from）
sh tools/flash.sh --only <阶段>                   # 只跑一个阶段
sh tools/flash.sh --help                         # 全部选项和环境变量
```

- `--old-system`、`--system`、`--slices` 在 preflight 时记进进度文件，之后续跑不用再给。
- **布局菜单**（不给 `--layout`、在终端里运行时出现）列出两种布局各自会清除什么、能不能自己开机、Touch ID 能不能解锁，以及两边各阶段的进度和写过设备的节点。直接回车选上次选的（第一次是单系统），再输入 `y` 确认。不是终端时沿用上次的选择。
- **不能中途换布局**：单系统已经开始覆盖 s1/s2 以后，不能再选双系统（iPadOS 可能已经没了）。双系统写盘写到一半时选单系统会被拒绝，确定要放弃双系统加 `--switch-layout`（还要输入确认词 `switch-layout`）。
- 写设备的阶段要输入确认词，输入别的内容就取消：`delete-old`；`wipe-install` 第一次覆盖 iPadOS 时是 `erase-ipados`，续跑或重装时是 `wipe-install`，装好后只因为改了开关而重跑补丁时是 `apply-settings`；`boot`。
- Ctrl-C 中断时，当前阶段不会记为完成，脚本会提示从哪里继续。
- `--dry-run` 时后面的阶段会因为前面没有真跑而打出警告，这是正常的。

### 路径与环境变量

命令行优先，其次环境变量，最后默认值：

| 选项 | 环境变量 | 默认 | 用途 |
|---|---|---|---|
| `--repo` | `REFRACT_REPO` | 从脚本所在目录往上找含 `core/target.py` 的目录 | refract 仓库 |
| `--python` | `REFRACT_PYTHON` | `<仓库>/.venv/bin/python`，没有时用 `python3` | 运行 refract 的 Python |
| `--work-dir` | `REFRACT_FLASH_DIR` | `<仓库>/build/flash` | 日志（`logs/flash-<时间>.log`）、进度文件（`j81-single.state`、`j81-dual.state`）、临时文件 |
| `--backup-dir` | `REFRACT_FLASH_BACKUP_DIR` | `<仓库>/backup/flash` | `state/` 备份、挪走的旧工作目录 |
| `--ipsw-ipados` | `REFRACT_IPSW_IPADOS` | 无（下载） | 已下载好的 iPadOS 15.8.8 IPSW，校验 sha256 后链接进 `<仓库>/ipsw/` |
| `--ipsw-macos` | `REFRACT_IPSW_MACOS` | 无（下载） | 已下载好的 macOS 12.6 IPSW，同上 |

refract 自己的 `state/` 和 `ipsw/` 固定在仓库里。默认的工作目录和备份目录都在 `.gitignore` 覆盖的 `build/`、`backup/` 下，不会被提交；清理 `build/` 时注意进度文件也在里面。

## 阶段一览

单系统：`prepare → preflight → delete-old → new-record → build → wipe-install → boot → post-boot`

双系统：`prepare → preflight → new-record → build → wipe-install → boot → post-boot`

| 阶段 | 做什么 | 写设备 | sudo | 需要 iPad |
|---|---|---|---|---|
| `prepare` | 显示检出状态（不切分支、不 pull），只初始化缺的子模块，需要时跑 `tools/bootstrap.sh`，下载（可续传）并校验两个 IPSW，跑 `tools/doctor.py`（有错误先重跑一次 bootstrap，仍有就停） | 否 | 否 | 否 |
| `preflight` | 核对本脚本依赖的 refract 功能、磁盘空间、IPSW、残留挂载；检查 `state/` 的属主；备份 `state/`；`slots list --json` 核对系统记录；单系统还会 `slots verify` 校验 donor 快照；打印整个计划 | 否 | 否 | 否 |
| `delete-old`（单系统） | 给了 `--old-system` 时：先把它的工作目录挪进备份目录，再 `slots delete <编号>` 删除它的两个卷和记录；没给就跳过 | 是（只删旧系统的卷） | 是 | DFU 或 ramdisk |
| `new-record` | `slots new macos12 --slices 1/2`（单系统）或 `--slices <S/D>`（双系统）；双系统已有记录时跳过。之前在开关菜单里选的开关这时写进记录 | 否（只改记录） | 否 | 否 |
| `build` | 在本机全量构建；双系统重装时先把旧工作目录挪进备份目录。报告 lse_tramp 放置率和启动组件 | 否 | 是 | 否 |
| `wipe-install` | `install --system <编号>` 全新安装，装完再 `build` 一次；核对记录、kbtoken 的决定；单系统装完再备份一次 `state/` | 是 | 是 | DFU 或 ramdisk |
| `boot` | `boot --system <编号>`，首次启动 | 否（只发启动链） | 是 | DFU |
| `post-boot` | 打印首次启动后的检查清单（每次都打印） | 否 | 否 | 否 |

单系统在 `delete-old` 之后、`wipe-install` 之前，iPadOS 原样在 s1/s2 上，iPad 能正常开机。可以在这里停下，以后再继续。

不用 `refract.py all --system new:macos12` 一步到位的原因：`all` 把建记录、安装、构建、启动连着跑，最后直接等 DFU 启动。拆开以后每一步都能单独续跑，覆盖 iPadOS 之前还能先确认构建没问题。设备上的结果和 `all` 相同。

## 各阶段的手动做法

下面的命令都在 refract 仓库根目录执行。

### prepare

```sh
git status --short; git log -1 --oneline
git submodule status --recursive              # 有 '-' 开头（没初始化）时才执行下一行
git submodule update --init --recursive       # 有 '+' 开头的子模块时不要执行，先手动处理
sh tools/bootstrap.sh                         # 缺 .venv 或 doctor 报错时
.venv/bin/python tools/doctor.py --target j81-macos12   # 退出码非 0 就停下
echo "4de5c8c453328205b1e741faae218ee0f7848993334ff77f690c5a64a765a623  ipsw/iPad_64bit_TouchID_15.8.8_19H422_Restore.ipsw" | shasum -a 256 -c -
echo "5113f8d3c77fd725ea6357ced5764bc57183d2d388492c58c46ff2729d0658e5  ipsw/UniversalMac_12.6_21G115_Restore.ipsw" | shasum -a 256 -c -
```

### preflight

```sh
mount | grep "$PWD/"                                       # 应为空；有就 hdiutil detach <挂载点>
mkdir -p backup/flash && tar -czf backup/flash/state-$(date +%Y%m%d-%H%M%S).tgz state
.venv/bin/python refract.py --device j81 slots list
.venv/bin/python refract.py --device j81 slots verify      # 有 donor 快照时：应输出「donor 快照完整」
```

脚本还会检查：

- `state/` 里有没有当前用户写不了的文件（某次 sudo 运行被强行结束时可能留下 root 所有的 `volumes.json.lock` 等）。有就停下，并给出修复命令 `sudo chown -R "$(id -u):$(id -g)" state`。不修的话，不经 sudo 的 `slots new`、`slots set` 会报 PermissionError。
- 清掉环境变量 `REFRACT_KBTOKEN_DUALBOOT`：单系统由 refract 自动判定开启 kbtoken，设了反而会写成 `dualboot`，运行时就不再检查容器；双系统则绝不能开。
- 单系统还没有 donor 快照时只警告：`wipe-install` 进 ramdisk 后、覆盖 s1 之前，refract 会自动从 s1 抓一份（也可以提前 `slots snapshot`，需要 DFU）。s1 已经不是原机系统而又没有快照时停下，refract 也会拒绝。

### delete-old（单系统，写设备）

```sh
mv build/systems/<旧编号> backup/flash/build-<旧编号>-deleted-$(date +%Y%m%d-%H%M%S)   # slots delete 会删这个目录
sudo .venv/bin/python refract.py --device j81 slots delete <旧编号>
.venv/bin/python refract.py --device j81 slots list           # 旧编号应已不在
```

refract 进 SSH ramdisk（设备要在 DFU），核对两个卷的卷名和记录一致（不一致就什么都不删），删加密的 Data 卷之前先加载 SEP，然后删卷、删记录、删工作目录。s1/s2 不在计划里。失败时 iPadOS 没被动过；修好原因后重跑本阶段，refract 只会删记录里还在、卷名对得上的卷。SEP 不应答时先把 iPad 断电重启一次。

### new-record（只改记录）

```sh
.venv/bin/python refract.py --device j81 slots new macos12 --slices 1/2     # 单系统
.venv/bin/python refract.py --device j81 slots new macos12 --slices 6/7     # 双系统（一定要写 --slices）
.venv/bin/python refract.py --device j81 slots list
```

双系统**一定要写 `--slices`**：不写时 refract 默认覆盖 s1/s2，iPadOS 会被作废。记录只是计划，安装时 refract 会核对设备上这两个分区已有卷的卷名，被别的卷占着就拒绝。单系统脚本会核对新记录在 s1/s2、版本 macos12、Data 加密。还没 `wipe-install` 时要撤销，执行 `slots delete <编号>`：没装过的系统只删记录，不碰设备。

### build（本机）

```sh
sudo .venv/bin/python refract.py --device j81 build --system <编号>
```

失败了不影响设备，修好原因后重跑本阶段。

### wipe-install（写设备）

```sh
sudo .venv/bin/python refract.py --device j81 install --system <编号>
sudo .venv/bin/python refract.py --device j81 build --system <编号>       # TrustCache 要收进安装产出的 cdhash
.venv/bin/python refract.py --device j81 slots list                       # 应为 已装 或 待识别
```

`install` 依次做：门禁（覆盖 s1 要有 donor 快照，没有时先从 s1 自动抓；核对设备 ECID）→ 核对已有卷的卷名 → 加载 SEP，删除并新建加密 Data（新卷密钥）→ 删除并按原号重建 System → 写入 macOS 12.6、用户态改写层和补丁，在新 Data 上建 systembag → 设置 role、记为已装。kbtoken 的决定打在日志里：

- 单系统应为 `Touch ID 设备包口令（kbtoken）：开启——单系统（…）`。如果是“不开启”，macOS 能正常用，但 Touch ID 只能录入、不能解锁，多半是记录里还有别的系统，或者新系统的 Data 不在 s2。
- 双系统应为“不开启”。如果是“开启”，脚本停下，不要启动这个系统；检查 `REFRACT_KBTOKEN_DUALBOOT` 和目标里的 `touchid_kbtoken_dualboot`，去掉后用 `--only wipe-install --force` 重装。

中断或失败后，重跑本阶段，脚本按断点选择续跑方式：

- 有 `build/systems/<编号>/.checkpoints/@rootfs-stream-complete`（rootfs 已写完）：改跑 `patch-rootfs`，从断点继续，不再清空分区。
- 没有这个标记：重新完整安装。
- 已经装好、只是重建启动包失败：只重跑 `build`。

```sh
sudo .venv/bin/python refract.py --device j81 patch-rootfs --system <编号>   # 有完成标记时
```

`rootfs-finalize` 只重跑收尾，不会把系统记为已装；续跑直接用 `patch-rootfs`。

单系统的 `wipe-install` 一旦开始，iPadOS 可能已经被清掉，而 macOS 还没装完，iPad 可能哪个系统都进不去。这是可以续跑的状态：不要用 Finder 恢复，断电重启 iPad、进 DFU，重跑本阶段。

### boot

```sh
sudo .venv/bin/python refract.py --device j81 boot --system <编号>
```

装完后设备停在 ramdisk 里，LLB 是原版。refract 会提示“需要手动进 DFU”并等待。

- 首次开机进设置助理，屏幕键盘常驻。进了桌面尽快按下面第 1 项核对一次 NVRAM。
- 电源键短按就是睡眠，核对完 NVRAM 之前别碰；长按 2 秒是“重新启动/睡眠/关机”菜单。
- 设置助理里 Siri、屏幕使用时间选“以后”；Apple ID 建议选“以后设置”，进了桌面再登录。要在设置助理里就登录 Apple ID，先在开关菜单里关掉 `trim_find_my`。

### post-boot（每次运行都会打印）

完整命令以 `sh tools/flash.sh --only post-boot` 的输出为准（它会按当前代码算出加了 `wdt=-1` 的 boot-args）。在 iPad 上的 macOS 里逐项检查：

1. **NVRAM**：common 分区只有约 2 KB，被 Mac 专用变量写满后睡眠会 panic。refract 的内核补丁会拦下这类写入，下面第一条一般什么都不输出。万一列出了东西才逐个删，不要用 `nvram -c`：
   ```sh
   sudo nvram -p | cut -f1 | grep -E '(^|:)(Bluetooth|bluetooth|preferred-|fmm-|efi-|LocationServicesEnabled|prev-lang|lca_has_keyboard|IAS|SystemAudioVolume)'
   sudo nvram -d <名字>
   ```
2. **看门狗**：开机后观察 10 分钟有没有周期性重启，再做一次内存压力测试。出问题就加回 `wdt=-1`（自定义 boot-args 整体替换默认值，必需项自动补上，所以要整串写全）：
   ```sh
   .venv/bin/python refract.py --device j81 slots set <编号> --bootargs "<默认值> wdt=-1"
   sudo .venv/bin/python refract.py --device j81 boot --system <编号>
   ```
3. **jetsam**：`launchctl print system/com.apple.WindowServer | grep -i jetsam`（以及 `watchdogd`、`gui/501/com.refract.osk`）。
4. **蓝牙串口**：`ls -l /dev/uart.bluetooth /dev/cu.BLTH`，前者应为 `crw------- root`，后者是指向它的链接；`kickstart -k` 重启 bluetoothd 后蓝牙键盘应能重连。
5. **Wi-Fi 权限**：普通用户 `airport -I` 应有输出，`airport -z` 应失败、加 sudo 后成功；日志里看 AWDL、隔空投送有没有 EACCES。
6. **LSE 跳板放置率**：构建日志里 `lse_tramp 放置` 一行，或 `build/systems/<编号>/macos-userland.json`。
7. **触摸、键盘、转屏**：删除键和方向键连发、松开即停；快速打字不连出同一个字母；键盘不挡菜单；只在两个横屏方向间转屏。
8. **亮度下限**：快速把亮度拖到 0，应被拉回到很暗但可见。
9. **温控**（开关 `ios_thermalmonitord`）：`pgrep -l thermalmonitord`、`pmset -g therm`、`log show --last 10m --predicate 'process == "thermalmonitord"'`。不热时也明显降频、亮度被压低、进程反复崩溃，或者长时间高负载后机身烫手却从不降频，就把这个开关关掉。
10. **PinchAxis**：Safari 里双指缩放没反应时，`sudo defaults write /Library/Preferences/com.refract.touch PinchAxis -int 0`（依次试 0、1、2），再 `sudo notifyutil -p com.refract.touch.config`；改完确认 plist 仍是 root 所有。
11. **kbtoken**：
    - 单系统（应当开启）：`cat /usr/libexec/refract-kbtoken.allow` 应为 `single`；`sudo /usr/libexec/refract-kbtoken --status` 应显示开启、容器里只有本系统、解锁令牌在。日志里出现“双系统检查：容器里还有卷 …”就说明被拦下了，用 `ioreg -r -c AppleAPFSVolume -l -w0 | grep -E '"(BSD Name|Role|RoleValue)" ='` 看是哪个卷。录入指纹后锁屏，应能用指纹解锁。设计如此：设备包口令明文存在 `/private/var/db/refract-kbtoken`（root 600），拿到这台 iPad 的人能读出数据。
    - 双系统（必须关闭）：`/usr/libexec/refract-kbtoken.allow` 应当不存在，`--status` 应显示没有开启。iPadOS 里不要设口令或 Touch ID。
12. **其他**：GL/Metal 应用反复开关；相机。

## 开关

开关的默认值来自 `ports/j81.py` 和各补丁的声明。开关菜单里改的只写进这个系统的 refract 记录（`refract.py slots set <编号> --setting 键=值`；和默认值相同时写 `键=` 去掉覆盖），不改 ports。`refract.py slots settings <编号或 macos12>` 列出默认值、覆盖和实际值。开关菜单和 `--settings` 需要 refract 支持开关覆盖（`slots settings`）；不支持时脚本跳过开关，按默认值安装。

菜单：输入编号切换开/关（可一次输入多个，空格分开），`a` 接受，`d` 全部恢复默认，`q` 不改退出；接受后列出最终的开关，再输入 `y` 才写入。非交互：`--settings 键=值,…`（值 `true`/`false`/`default`）。菜单先列下表里的开关，refract 里新加的布尔开关排在后面。

| 开关 | 开的作用；开着或关掉会失去什么 |
|---|---|
| `trim_software_update` | 关掉自动检查/下载/安装系统更新、停更新通知（本移植只支持 21G115，自动装上新版就起不来）；XProtect 等安全数据也不再自动更新 |
| `trim_find_my` | 停“查找我的 Mac”；丢失后定位、远程锁定/抹掉不可用。要在设置助理里登录 Apple ID 先关掉 |
| `trim_classroom_screentime` | 停课堂、屏幕使用时间、使用情况记录 |
| `trim_tips_gamecenter` | 停“提示”和 Game Center（蓝牙手柄照常） |
| `trim_spotlight_content` | Spotlight 不索引 `/Users`；App、系统设置照常能搜 |
| `trim_siri_suggestions` | 停 Siri 与 Siri 建议类后台，新用户 Siri 默认关（听写照常） |
| `trim_analytics_submission` | 不自动上传诊断与分析数据 |
| `disable_background_gpu_analysis` | 停照片/媒体的后台 GPU 分析（有卡死风险）；照片里的人物、场景识别与回忆不在后台生成 |
| `visual_defaults` | 新用户首次登录换成静态纯色墙纸（省 GPU） |
| `reduce_transparency` | 新用户首次登录打开“减少透明度”（省 GPU） |
| `ios_thermalmonitord` | 用 iPadOS 自带的 J81 温控（未充分上机验证）；关掉则只剩硬件温度保护 |
| `brightness_floor` | 亮度有下限，滑块拉到 0 不黑屏 |
| `auto_brightness` | refract 自己的环境光自动亮度（系统自带的开着时让路，未充分验证） |
| `hardware_buttons` | Home 键与电源键的行为（单击桌面/双击调度中心/长按启动台；短按睡眠、长按关机菜单） |
| `window_button_targets` | 窗口左上角三个按钮的触摸放大 |

改了开关以后：

- 还没装（或这次会整个重装）：安装时直接按新开关装。记录还没建时，开关先记在进度文件里（`settings_pending`），`new-record` 建好记录后马上写进去。
- **已经装好**：脚本把 `wipe-install`、`boot`、`post-boot` 记为未完成。下次 `wipe-install` 只跑 `patch-rootfs`（只重做开关值变了的补丁）再 `build`，**不重装、不清数据**，确认词 `apply-settings`；然后照常 `boot`。设备要在 DFU 或 ramdisk。
- 手动：`slots set <编号> --setting <开关>=false`，然后 `sudo … patch-rootfs --system <编号>`、`sudo … build --system <编号>`，再 boot。只改记录、不跑 `patch-rootfs` 就 boot，refract 会警告系统卷上的文件还是旧的。
- 用户级的默认值（墙纸、减少透明度、Siri 关）每个用户只播种一次，事后关掉开关不会撤回。

## 日常启动

```sh
sudo .venv/bin/python refract.py --device j81 boot --system <编号>     # iPad 先进 DFU
```

- 单系统：直接按电源键开机进不了任何系统（卡苹果标志、反复重启或停在恢复模式），这是预期的；强制关机后进 DFU 再引导。
- 双系统：平时直接开机就是 iPadOS。
- 睡眠和唤醒照常，不需要重新引导；关机或电量耗尽以后才需要。
- LLB 保持原版，不要改成 `llb dfu`：睡眠唤醒要靠原版 LLB。

## 恢复与排错

| 停在哪里 | 设备状态 | 怎么办 |
|---|---|---|
| `preflight` 之前或之中 | 没动过 | 修好后重跑 |
| `delete-old` 失败或中断 | 旧系统的卷可能删了一半；iPadOS 完好 | 进 DFU，`--phase delete-old` |
| `delete-old` 之后、`wipe-install` 之前（单系统） | 只有 iPadOS，能自己开机 | 随时可以停在这里 |
| `wipe-install` 失败或中断（单系统） | iPadOS 可能已清掉、macOS 没装完 | 不要用 Finder 恢复。断电重启 iPad，进 DFU，`--phase wipe-install`，按断点续跑 |
| `wipe-install` 失败或中断（双系统） | iPadOS 完好；这个 macOS 没装完，不要启动它 | 进 DFU，`--phase wipe-install` |
| `boot` 失败 | macOS 已装好 | 进 DFU，`--phase boot` |
| 要整个重装 | — | `--only wipe-install --force`（会清空这个系统的卷，确认词 `wipe-install`） |

- **备份**（默认在 `backup/flash/`）：`state-<时间>-<阶段>.tgz` 里有记录、donor 快照和 IM4M，**不要删**。`state/` 坏了才用：先 `mv state state.broken-<时间>`，再 `tar -xzf backup/flash/state-<时间>-<阶段>.tgz`。`build-<编号>-*` 是挪走的旧工作目录，只用来对照排查，不能拿去启动。
- **端口被占**：`lsof -nP -iTCP:2223 -sTCP:LISTEN`，结束残留的 iproxy；属于 root 时要用 sudo。
- **镜像残留**：`hdiutil info` 查看，`hdiutil detach <挂载点>` 卸载。
- **写入老是断线**：换线、换口、别碰线，然后从断点续跑。
- **`slots new` / `slots set` 报 PermissionError**：`sudo chown -R "$(id -u):$(id -g)" state` 后重跑。
- **单系统删完旧系统后 `slots list` 里还显示那两个分区、内容为空**：只影响显示，不影响安装和 kbtoken。
