# 代码结构与新增设备

目标 = 设备 × 系统（如 `n56-ios16`），由 `core/target.py` 合成运行时清单 `ctx.t`；共用 Flow 决定执行阶段。

```text
refract.py               命令行入口（--device 选设备，只有一台时可省略）
gui.py                   网页入口（--demo 用演示数据）
web/                     网页：server 收请求、runner 跑阶段、systems 读写系统记录、commands 拼命令行；static/ 是页面（原生 ES module，文案在 static/i18n/）
core/                    与设备无关的框架
  target.py              设备 × 系统合成清单；当前设备；state/<设备>/；主机工具表
  flow.py                构建、安装、启动的阶段
  patch.py               按目标的设备、系统、越狱方式找到补丁目录，按功能选择、排依赖
  slots*.py              系统记录与分区（原机分区布局取自设备配置）
devices/<设备>.py        机型：硬件、原机系统 native、原机分区 slices、ramdisk、donor 白名单、补丁要用的机型数值；几乎一样的机型共用 devices/_<SoC>.py
systems/<系统>.py        系统本身：版本、卷命名、越狱方式、Data 保护、hooks
ports/<设备>.py          设备装各系统：donor 来源、补丁基底、默认功能；同芯片共用 ports/<SoC>.py
patches/
  lib/                   工具库（不注册补丁）
    epitaxy/             把别的内核里的驱动搬进来的引擎
    kernel/              内核：image 读写、kc_expand 扩容、kext_layout 找空位、merged_kc 读 12 的合并式内核、cave 代码洞、kcc 与 macho_object 编译载荷、lse_emul 补指令、KC 打包
    userland/            系统卷：macho_patch 改写重签、dyld_cache 改共享缓存、dsc_derive 派生库、arm64e 改写
    keys/                钥匙包：bagkey、systembag
    devicetree.py        设备树读写；model.py 取机型数值；parallel.py 多核
  shared/                跨设备、跨系统（如 set_roles、kernelcache、apticket）；kc/carry/ 是搬驱动时几个芯片共用的对照事实
  jailbreak/<越狱>/      只为越狱做的：checkra1n（13、14）、palera1n（15 起，另有 upstream/ 固定的上游包、runtime/ 首次开机的核对程序）；下面的 <系统>/ 是各系统的数据。common/ 是 SSH 登录方式和密钥
  apple_bugs/            苹果自己的 bug，和移植无关，一个 bug 一个文件，各系统要改的位置在文件里的表，清单见 [apple-bugs.md](apple-bugs.md)
  system/<系统>/         某系统、不止一种芯片用（如旧 SEP 与闪存协议、写系统）
  device/<SoC>/          同 SoC 多机型、多系统共用（s5l8960x = A7：J71、J72、J85、J86；t7000 = A8：N56、N61、J96、J97；t7001 = A8X：J81、J82；s8000 = A9：N66）
  device/<SoC>/<系统>/   SoC × 系统：只有这颗芯片的这个系统用的
state/<设备>/            本机状态（不进 Git）：<ECID>/<标记>/ 下是随刷机作废的分区记录、IM4M、donor 快照、LLB 备份（core/generation.py）
docs/<设备>/             设备文档（README.md）与各系统结论（<版本>.md）
```

## 补丁组

每个组下面只有 `ibss/`、`ibec/`、`kc/`、`dt/`、`rootfs/` 几个目录（用到哪个建哪个）。一个补丁一个文件：实现在前，`Patch` 子类在后。几个补丁共用的代码、要用的 `.c`、`.S` 和编到设备上跑的程序都放在旁边；只带一两个资源的步骤，资源放在旁边、名字和步骤对应（`activation.py`、`activation.h`）；文件多的步骤放进目录，主文件和目录同名（`rootfs/thermal/thermal.py`）。不用 `__init__.py`。只有 `core/` 自己用的设备程序在 `core/device/`。

加载时只登记文件里自己写了 `id` 的补丁类；没写 `id` 的文件是辅助代码，不会加载。文件名就是步骤名。复用别处的补丁要继承它、再写一遍 `id`。只有部分芯片用的，实现放在 `lib/`（如 `lib/userland/bluetoothd.py`），由芯片目录继承登记。

放在能放的最通用的一层：

- 和芯片无关的进 `system/<系统>`，几个系统做法相同的进 `shared`；
- 同一颗芯片几个系统相同的进 `device/<SoC>`，只有一个系统用的进 `device/<SoC>/<系统>`；
- 只为越狱做的都进 `jailbreak/<越狱>`，各系统的进它下面的 `<系统>/`；
- 原版系统在原厂机型上也有的毛病进 `apple_bugs`，步骤 ID 用 `apple.` 开头，归到补丁 `apple.bugs`；
- 同一颗芯片的机型之间只差数值的，补丁放 `device/<SoC>`，数值写进 `devices/<设备>.py`（补丁里用 `patches/lib/model.py` 的 `hw` 取），补丁里不按机型分支。

**通用目录里不放某个系统的数据**，文件名也不带版本号。几个系统做法相同、只差地址或大小时：做法写成不带 `id` 的基类，放通用目录，要填的数据是类属性；每个系统在自己目录里放同名文件，继承它，填数据、写 `id`。只有一个系统特殊时，通用的那份照常写 `id`，由那个系统的同名文件覆盖。例如：

```text
shared/kc/rtbuddy_legacy.py               RtbuddyLegacy：做法，layout = None
system/ios15/kc/rtbuddy_legacy.py         class RtbuddyLegacy(rtbuddy_legacy.RtbuddyLegacy): id = "kc.rtbuddy_legacy"; layout = …
```

例外是把几个内核版本放在一起对照的事实表（`shared/kc/carry/`、`device/<SoC>/kc/` 的 `common.py`、`native.py` 等）：一行是一个函数，几列是几个版本，拆开就对不上了。

**`device/` 下的目录之间不能互相引用**，`lib/`、`shared/`、`jailbreak/`、`system/` 也不能反过来引用 `device/`（`core/test_patch_layout.py` 会查）。第二颗芯片也要用的，挪到通用层；只挪真的共用的那部分，别把一颗芯片自己的事实一起带过去。通用层的文件名、补丁 ID 按功能起，不带机型和 donor 的名字：内核底包都叫 `kc.base`，设备树底包都叫 `dt.base`，原机驱动都叫 `kc.native_drivers`。

目标按 `shared` → `jailbreak/<越狱>` → `jailbreak/<越狱>/<系统>` → `apple_bugs` → `system/<系统>` → `device/<SoC>` → `device/<SoC>/<系统>` 加载（`core/patch.py` 的 `groups`，不用登记），ID 相同的补丁以后面的组为准。依赖与顺序由 `requires`、`after` 描述；没有写明先后的按文件名排，各步骤在内核里依次占用空闲区，改名后要用 `refract.py compare` 确认内核没变。

每个 `Patch` 子类是一个步骤；`patches/groups.py` 按用途把步骤收成补丁（如 `kc.drivers`、`rootfs.system`），`list`、`--patches`、`--exclude` 认补丁名也认步骤名，同名时指步骤。执行、断点和启动包指纹仍按步骤，先后不变。加新步骤时记得写进这张表。

## 步骤的写法

同一件事在每个系统、每台设备上用同一个步骤名、同一种写法：

| 层 | 基类 | 只写 |
| --- | --- | --- |
| 内核 | `patches/lib/kernel/step.py` 的 `KernelStep` | `edit(ctx, ed)` 改字节，或 `build(ctx, source, work)` 产出新内核 |
| 设备树 | `patches/lib/devicetree.py` 的 `DeviceTreeStep` | 改树 |
| 系统卷 | `core/overlay.py` 的 `SourceOverlay` | `items`（从哪来、放哪、权限、要不要签名）和 `patch` / `derive`（产出文件） |

几个步骤要改同一个文件、只能合成一次的，由各步骤声明，通用步骤收齐了一起做：

| 步骤里写 | 收的是 |
| --- | --- |
| `cache_edits(ctx, cache)`：共享缓存的 `(地址, 原字节, 新字节)`；换算不到别的机型时写 `located_edits` | `rootfs.dyld_cache` |
| `launchd_edit(ctx, cache)`：增删 launchd 任务 | `rootfs.launchd_cache` |
| `signing_inputs(ctx)`：换进系统卷的程序（`SourceOverlay` 自动给出） | TrustCache |

rootfs 的 overlay/finalize 补丁若整文件替换或删除系统卷上的文件，用 `replaces(ctx)` 声明这些路径（整目录覆盖用 `core.patch.files_under`）；写系统（stream）时跳过它们，不先写原版再覆盖。底座写入用 `deploy_path(..., skip=stream_skip(ctx, 前缀))`。

实现要定位仓库根目录时向上找 `core/target.py`，不要写死 `parents[N]`，目录挪动时才不会断。

## 搬 kext（`patches/lib/epitaxy/`）

所有“把另一个内核里的 kext 搬进来”的移植共用这一套，各移植目录只放配置和特殊处理：

| 模块 | 作用 |
| --- | --- |
| `match` | 两个内核的函数、全局数据自动配对，不需要符号和手工地址表。给不出或给错的才手工写，并附证据 |
| `relocate` | 整段搬代码：改写 `adrp/add/ldr`、跳转和字面量，认不出的用法直接报错 |
| `emit` | 指针表、Mach-O 头、KASLR 槽表、prelink 条目 |
| `isa` | 指令编解码：`b/bl/adrp/ldr` 的编码与取目标、整段扫描。补丁里不要自己拼位 |
| `carry` | 升级内核版本时，把补丁里写死的旧地址逐个搬到新内核，搬不动的说明原因 |

配套（`lib/kernel/`）：`image.py` 的 `Editor` 改内核字节（写前核对原值），`cave.py` 分配空闲区并记账，`kext_layout.py` 找段间空位，`macho_object.py` 编译 C 载荷。

引擎本体在 `epitaxy/classes/`：父类变大、虚表插槽时，改字段偏移、虚槽号、实例大小并重建虚表。每次移植写一份配置，用 `REFRACT_PORT` 选。两个入口按旧内核的格式分：

- `family_port`：旧内核是 12 那种合并式的，先把散开的驱动合成 Mach-O 再搬；
- `carry_build`：旧内核是分段式的（13 起），整段搬。

## 同一版系统、不同机型的内核

同一份 IPSW 里几个机型的内核，本体和共有的 kext 是同一次编译，只是 kext 排的位置不同。补丁的地址只按一个内核写，
别的机型在 `ports/` 里写 `kernel_reference`（参照内核），`patches/lib/kernel/same_build.py` 负责换算；补丁里用
`patches/system/macos12/kc/_sites.py` 的 `at(ctx, 地址或表)`、`load`、`module` 取。换算不了的（随芯片换的驱动）写进
`kernel_moved` 指的表（例：`patches/device/t7000/macos12/kc/moved.py`；原指令也不同的见 `patches/device/s5l8960x/macos12/kc/xnu_sites.py`）。

## 改系统卷上的二进制

| 要做的事 | 用 |
| --- | --- |
| 改几条指令、加依赖库、重签、取 cdhash | `patches/lib/userland/macho_patch.py`：`edit`、`add_library`、`sign`、`cdhash` |
| 编译放到 iOS 上的小程序 | `core/iosbuild.py` 的 `build_macho`；越狱环境里的用 `patches/jailbreak/palera1n/runtime/helper.py` |
| 往 macOS 系统卷加一层自己的程序和文件 | `patches/system/macos12/rootfs/layer.py`：`compile`、`overlay`、`Layer` |
| 改共享缓存 | 写 `cache_edits`；底下是 `patches/lib/userland/dyld_cache.py`：`plan_edits` 按 VA 算出字节、页哈希和新 cdhash，`apply_edits` 写到设备；整库重签的用 `patch_words` |
| 读共享缓存 | `core/dyld_cache.py`（只读，支持分文件） |
| 从共享缓存抽库、重建成独立 dylib | `patches/lib/userland/dsc_derive/`：各版本只写走哪几步（`derive.py` 的 `extract`、`sign`、`build_one`） |
| 往 TrustCache 加 cdhash | `core/trustcache.py` 的 `TrustCache.merge` |
| 多核并行 | `patches/lib/parallel.py` 的 `fork_map` |

补丁文件里只写改哪里、改成什么、为什么。

## 钩子

某个系统在通用阶段里需要额外步骤时，在 `systems/<系统>.py` 写 `hooks`（模块路径），core 在固定时机调用其中的同名函数，没有就跳过：`before_stage`、`build_before_rootfs`、`before_system_write`、`volumes_selected`、`save_layout`、`restore_layout`、`kernel_built`、`boot_manifest`。core 里不写某个版本、某台设备的判断。

## 新增设备

1. `devices/<设备>.py`：硬件、原机最后一个系统（IPSW、build、iBSS/iBEC 解密件路径）、原机分区、ramdisk、donor 白名单，以及补丁要用的机型数值。和已有机型几乎一样的（A7 iPad：`devices/_s5l8960x.py`，iPad Air 2：`devices/_t7001.py`，iPad mini 4：`devices/_t7000.py`）调用它的 `ipad()`，只写差别。
2. `ports/<设备>.py`：每个要装的系统一项，写 donor IPSW、补丁基底和默认功能。芯片已有的（A7：`ports/s5l8960x.py`，A8 iPhone：`ports/t7000.py`，iPad Air 2：`ports/t7001.py`，iPad mini 4：`ports/t7000_ipad.py`，两者相同的在 `ports/ipad5.py`）直接用它的 `ports()`，只写差别。新的 IPSW 在 `ports/ipsw_sources.py` 登记官方地址、sha256 和大小后会自动下载，没登记的要用户自己放进 `ipsw/`。只用到包里几个小文件的来源写上 `parts`，没有整包时从 Apple 只取那几个。
3. 补丁进 `patches/device/<SoC>/`（及 `<SoC>/<系统>/`）。`shared`、`system/<系统>` 自动复用；跨设备通用的工具提到 `patches/lib/`。
4. 新系统版本另加 `systems/<系统>.py`。
5. `docs/<设备>/README.md`：所需 IPSW、各系统可用功能；主 README 的设备表加一行。

```sh
python3 refract.py --device n56 list --target n56-ios16
python3 -m unittest discover -s core
```

`tools/` 只放在电脑上跑的东西：根下是上游工具（submodule）和环境初始化，`tools/host/` 是装依赖、签名、编译要用的，`tools/debug/` 是手动跑的调试与核对程序。装到设备上的程序放在用它的补丁旁边，启动 ramdisk 等公共流程用的放 `core/device/`。

## patches/lib/epitaxy

```text
把别的内核里的 kext 搬进目标 KC 的公共件，各移植共用；移植自己的目录里只放配置和特殊处理。

match     两个内核之间谁对应谁：不靠符号也不靠手工表，自动给出函数和全局数据的对应
relocate  搬代码：改 adrp/add/ldr、跳转、字面量
emit      写回：指针表、kmod_info 检查、Mach-O 头、KASLR 槽表、prelink plist 条目
audit     搬完审查：ioctl 命令号、枚举平移、参数约定、错认的入口
classes   类布局变了时改字段偏移、虚槽号、实例大小，重建虚表；各次移植的配置见 classes/port.py
carry     升级内核版本：把补丁里写死的旧地址逐个搬到新内核

顺序：match 出对应 → 移植方只补它给不出的 → relocate/emit → audit 报出来的逐条处理。
读内核用 patches/lib/kernel/image.py，找空位用 patches/lib/kernel/kext_layout.py，扩容用 patches/lib/kernel/kc_expand.py。
```

## patches/lib/epitaxy/classes

```text
类布局变了的 kext 怎么改：父类变大、虚表插了槽，驱动里写死的字段偏移、虚槽号、实例大小都要跟着改。只读，不碰设备。

port      移植配置：每次移植一份（两个内核 + 人工核实的事实），port.use 或环境变量 REFRACT_PORT 选
images    旧、新两个内核的统一视图（合并式、分段式都行）
prepare   派生数据：函数对应、字段布局、推出的类型；缺了或源码改了自动重算
rewrite   改写计划：顺着类型流找出每一处要改的指令
两种搬法：旧内核是合并式的由 family_build 逐个对象重组（J72）；分段式的整段搬，类的部分由 carry 处理（J81）
review    全部审查；ledger 列出没有定论的访问
```
