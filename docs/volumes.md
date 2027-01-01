# 系统与分区：多系统安装与启动

网页：主界面顶部的“系统”下拉，加上“系统与分区”弹窗（旧地址 `/volumes` 会跳过来）。命令行：`refract.py <阶段> --system <编号>` 与 `refract.py slots <动作>`。

## 系统记录

设备上装的每个系统记一条（`state/volumes.json`）：

- 编号：版本号，如 `15`；同一版本装多份时，第二份起加序号（比如 `15` rootless、`15-2` rootful）。
- System / Data 分区号。
- 卷名：系统名称就是 System 卷名，Data 卷是 `名称 - Data`（照 Mac 的 Macintosh HD / Macintosh HD - Data）。默认名称如 `iOS 15`、`macOS 12`，同版本再装一个是 `iOS 15 (2)`；新建时 `--name` 或网页分区卡上的“名称”可自定。认领的沿用设备上的原名，不能改。
- 配置：feature、越狱方式、Data 加密、boot-args。构建、启动、重建都用它，和界面上当时勾了什么无关。
- 状态：是否已装、启动包输入哈希、是否过期。

编号取最小空号；分区默认覆盖 s1s2 安装，选「新分区」、s1/s2 被占或系统默认装新分区时取最小空号：删掉 `15`（s4/s5）后，下次新建还是 `15`，选新分区还是 s4/s5。

安装位置也可以选「覆盖 <别的系统>」（命令行 `slots new 15 --replace 14`）：用它的分区，开始清盘前它照常能启动，清盘时记录和启动包一并删掉。同一版本直接选它重装。

分区内容（`content`）单独记录分区上实际放着什么（`12 Sys`、`15 Data`、空）。donor 门禁看的是它。

## 分区规则

| 分区 | 给系统用 | 格式化 | 删除 |
|---|---|---|---|
| s1（原机 System） | 可以，需要 donor 快照 | 可以，需要 donor 快照 | 禁止（删系统时只清空） |
| s2（原机 Data） | 可以 | 可以 | 禁止（删系统时只清空） |
| 其他 System / Data 卷 | 可以（属于别的系统时除外） | 可以 | 可以，属于系统的成对删除 |
| 基带、Preboot、Update、Hardware 等 | 禁止 | 禁止 | 禁止 |
| 认不出类型的卷 | 禁止，确定没用就先删掉 | 可以 | 可以 |
| 空号 | 可以 | — | — |

**16 起的 Preboot 卷**：16 把一部分系统（cryptex：共享缓存、Safari 等）移到了 Preboot。`volumes` 阶段给系统另建一个 `名称 - Preboot` 卷（取最小空号），重装时换新，删系统时一起删。内容直接展开放进去，没有苹果的封印；开机时 dyld 按设备树卷表把它挂到 `/private/preboot`。它只按角色找卷，所以容器里已有 Preboot 时（原机 15 的机型，或已装了一个 16）不另建，也不挂那一个，内容放在 System 的 `/private/preboot` 目录。更早装的 16 也是放在目录里，照常能用。J72 上已验证建卷这种能开机。

能不能用只看卷的类型（role，role 为空时看内容），不看编号，System 和 Data 怎么配都行；写盘前还会按设备上的实际类型再核对一次。只覆盖 s1、s2 其中一个，原机系统同样开不了机。

基带数据卷有没有、在哪个分区，以 `slots identify` 读到的为准（按卷的 role `0x80` 或卷名认）；还没识别过时用 `devices/<设备>.py` 的约定。没有单独基带卷的设备（如 J72 的 12.5.8），s3 就是普通分区，设备树里的 `Baseband-Data` 挂载项也会去掉（iOS 12 的 Data 里也没有 `baseband_data` 目录）。识别结果和约定不同时，启动包会判为过期并重建。

**覆盖 s1s2 安装**（`--slices 1/2`，网页分区卡「安装位置」里选；支持的系统默认都是它：不给 `--slices` 时 s1/s2 空着就覆盖，被别的系统占着才取最小空号；端口清单写 `default_placement: "new"` 可改回空闲分区）。N56 / N61 的 iOS 14、15、16 也可以覆盖，但还没上机验证，所以默认装到新分区。这一代还没有 donor 快照时（新设备、刷机后），第一次写盘会在进 ramdisk、核对设备身份后先从 s1 自动抓；s1 上已不是原机系统又没有快照时拒绝。装好的系统不能换位置，要换就删除后重新新建：系统直接占原机 System/Data，原机系统与数据作废，容器里只剩原厂那几个卷，不多出一对空分区，刷机时也和原厂布局一致。s1/s2 装上后卷名改成系统名称，删系统时清空并改回 System/Data。

## 安装

```sh
python3 refract.py slots identify             # 读设备分区（新系统分配分区以它为准）
python3 refract.py all --system new:15   # 新建并装一个 iOS 15，取最小空闲分区
python3 refract.py all --system new:15 --slices 6/7 --jailbreak-mode rootful
```

网页里：顶部选“新建 iOS …”，执行写盘阶段时，本次还没读过分区就先进 ramdisk 读；读完在阶段卡片上确认 System/Data 分区与 Data 加密，点“确认分区并执行”才建记录并开始写盘。

`volumes` 阶段：设备上已有的卷，名字必须是这个系统的（s1/s2 还是原机卷名时放行），否则拒绝；Data 删卷重建（加密 Data 的卷密钥由 systembag 保护，只清空文件解不开），缺的卷按记录里的号新建，System 删卷后按原号原名重建（不用 rm，快照一并释放）。iOS 15 只在这里新建的 Data 卷上创建 systembag。要保留 Data 见下。

### 保留数据（重装、升降级）

`--keep-data`，网页里是「保留数据」开关：System 照常重建，Data 只加不删。可以沿用原机 iOS 12 或 refract 装的 iOS 系统的 Data；iOS 和 macOS 之间不通用。J72 上 13 → 14 → 15 → 16 和 16 重装都已上机。

1. 动任何卷之前先挂上 Data，加载它自己的钥匙包并试写一次；写不进去、来源不明或加密方式不同就停。
2. 重建 System，卷名和记录改成新系统，密钥标签照常迁移。
3. 新系统的 `/private/var` 里 Data 上没有的才补进去。同版本重装、前后都是 rootless 时，越狱环境和插件也留着；换了版本或越狱方式就清掉重装，插件要重新装。

有锁屏密码也不用先关：根目录、`mobile/Library` 等目录里新建的文件默认要首次解锁后才能写，补文件时把这些目录临时改成开机就能写（`patches/lib/keys/dprotect.c`），补完改回去，不用输密码。J72 的 14.8 上只试过写临时文件，带密码的完整升级还没上机。

**升级后走不走完整设置**，只看 Data 里 `com.apple.purplebuddy.plist` 的 `SetupDone`：有，最多问几个新选项；没有，就从头设置。苹果升级时既不写也不清它。所以升级前要在旧系统里走完设置、进到桌面，再正常关机。J72 上 13 → 14 走了完整设置：14 认出了是升级（`didUpgrade=1`），文件也读得出来，但里面没有 `SetupDone`、`SetupVersion`；13 上为什么没留下还没查清。

和苹果自己的更新对照过（15.8.8 的 iTunes 更新和 OTA ramdisk）：两者都不留“这是升级”的标记，新系统开机后拿 `com.apple.migration.plist` 里的上次版本号和自己比。它们对 Data 做的事：

| 苹果的步骤 | 我们 |
|---|---|
| 把系统自带的 `staged_system_apps`、预装资源、`wireless/Library` 挪过去（先放 Update 卷） | 直接补进 Data，已有的同名文件不覆盖；`staged_system_apps` 和苹果一样整个换新 |
| 按选项删 MobileGestalt 缓存 | 没做；默认也不删，新系统自带迁移插件 |
| 空间不够时删缓存、可清理的照片和邮件、日志 | 没做，空间要自己留够 |
| 有锁屏密码：OTA 先存好解锁凭据；iTunes 更新后由 PreBoard 让用户输密码，再开始迁移 | 没存凭据，走 PreBoard。J72 上 14 → 15、15 → 16 都弹出来过；当时迁移程序读不到输密码后存的凭据，十秒左右又锁上，16 的邮件迁移等满 10 分钟才跳过。12 的 SEP 不认新版读凭据请求，13～17 已改发旧版，还没上机 |

第一次开机的数据迁移会花一段时间，别中途强制重启；被打断的话，下次开机会重来。

降级能装，但旧系统不一定读得懂新系统改过的数据库，苹果也不支持这样做，重要数据先备份。装好以后重跑 `rootfs`、`patch-rootfs` 都不会清 Data，只有 `volumes`、`install`、`all` 不带这个选项时才会。实现在 `patches/lib/keys/keep_data.py`。

### 钥匙包密钥

`systembag.kb` 用可擦除存储里的一把密钥加密，苹果固定用 `BAG1`。设、改锁屏密码和登记 iCloud 备份钥匙包时 `keybagd` 会换掉它，共用 `BAG1` 的另一套系统就开不了机（`fileIV to wipeIV mismatch`）。

所有由 refract 装的系统都按 Data 分区号用自己的标签（s4 → `RS04`），`BAG1` 只留给原机系统；覆盖了原机系统的就用 `RS02`。iOS 13～16 改 `keybagd` 里写死的三处标签，macOS 不会换这把密钥，只改文件里的标签。`volumes` 动卷之前先占位，放不下就停；`patch-rootfs` 收尾时把密钥复制过去并改文件里的标签，已装的系统重跑一次即可迁移，数据保留。建过的标签记在系统记录里，没有系统在用的（删了系统、装到一半换了分区）下次写盘或删系统时擦掉。J72 上 `BAG1` → `RS02` 已验证。实现在 `patches/lib/keys/bagkey.py`。

记账在各阶段完成时自动做：`patch-rootfs` 写完补丁和 Data 上的系统编号标记后记为已装；`build` / `boot` 按 `boot.json` 记下启动包哈希。端到端、分步、`slots install` 结果相同。

## 配置与启动

- 已有系统：`--features` / `--with` / `--without` / `--jailbreak-mode` / `--bootargs` 会记进它的配置（另指 `--workdir` 时只在本次生效）。网页里在选项抽屉改，自动保存到当前系统。
- 已装系统的 Data 加密由卷决定，不能改。
- 配置变了启动包就过期；`boot` 发现启动包与配置不符会先重建。
- 启动：`refract.py boot --system 15`，或网页“启动系统”卡片里选。原机 12：`slots boot 12`。
- 启动时 iBEC 起来后显示 N56 原版开机 logo（`setpicture 0x5`：0x4 让 iBoot 按机身颜色反色，白色机器白底黑苹果）。

## 开机方式（LLB）

`refract.py llb status|dfu|restore`（需要 ramdisk）：

- `dfu`：把 LLB 位置换成 logo（同一张 ticket、类型不对），SecureROM 加载失败落进 DFU，开机默认进 DFU，不用按键。之后 `boot` 发现设备在 ramdisk 且 LLB 是 logo 时会自动重启等 DFU。A7（J71、J72、J85）禁用：改完后 ramdisk 也起不来，没法写回原版 LLB，只能用 Finder 恢复。
- `restore`：写回原版 LLB，正常开机进原机 iOS 12。
- 原版 LLB 备份在 `state/llb/<ECID>/llb.img4`，每次读到原版都会更新（刷机后 ticket 会变）。
- 端到端可用 `all --llb dfu|restore` 在启动前设置，网页里是“装完后的开机方式”。

## 改名、删除、认领、格式化

- `slots rename <编号> <名称>`：改系统名称。设备上已有它的卷时进 ramdisk 改卷超级块里的卷名，再改记录；网页在“系统与分区”里点“改名”。
- `slots delete <编号>`：只删卷名与记录一致的卷（s1/s2 只清空并改回原机卷名），然后删记录和 `build/systems/<编号>`。没装过、设备上也没有它的卷时只删记录。
- `slots adopt <版本> sN sM`：认领设备上已装、没有记录的系统。检查 System 版本，给 Data 写新编号标记；配置按目标默认，标为“配置未知”，启动前会重建启动包。
- `slots format sN`：清空分区内容（文件级）。用到它的系统变成未装。

## 设备身份与 donor 快照

- 设备 ID 是 ECID，自动读取：DFU 阶段用 `irecovery -q`，ramdisk 内用 `ioreg -p IODeviceTree -k unique-chip-id`。第一次读到时写入记录，之后不一致就拒绝，用 `slots rebind-device` 改绑。
- 写盘前核对身份。
- 覆盖 s1 之前必须有 donor 快照（写盘时自动抓，也可手动 `slots snapshot`，存 `state/donors/<ECID>/`，白名单见 `devices/n56.py`）。12.5.8 rootfs 里没有 `Mav10` 基带固件、`factorydata`、`sep-firmware.img4`，只能从设备拿。

## state 的自动备份

IM4M、系统与分区记录、donor 快照和原版 LLB 只在 `state/` 里有一份，覆盖 s1 之后 donor 快照也抓不回来。所以写设备的操作（`volumes`、`rootfs`、`patch-rootfs`、`rootfs-finalize`、`install`、`all`，`slots` 的 `rename`、`delete`、`adopt`、`format`，`llb dfu|restore`）会自动备份 `state/<设备>/`：

- 第一次写之前一次，成功结束后再一次；`all` 装完但后面构建或启动失败时也会备份。内容和最近一个包相同时不重复打包。
- 存成 `backup/state/<设备>/state-<时间>-before|after.tar.gz`，权限 0600，不进 Git。`REFRACT_STATE_BACKUP_DIR=<目录>` 可以改到另一块盘（用 sudo 时写在 sudo 后面：`sudo REFRACT_STATE_BACKUP_DIR=… .venv/bin/python refract.py …`）。
- 打完包重读一遍，逐个文件核对 sha256。备份失败（空间不足、权限不对、核对不上）只警告，不拦写设备。
- 保留最近 10 个；它们都不带 donor 快照时，另外留着最近一个带的。
- `sshramdisk/` 能重新生成，不在包里。包里有本机的 IM4M、SSH 密钥和 keybags，不要发给别人。

恢复要手动做：先把现在的 `state/<设备>/` 改名留着，再解包，把里面的 `state/` 改名成 `state/<设备>/`。原机刷过之后，旧包里的 IM4M 和 donor 快照就不能再用了。

## 分区识别

都用 `core/volume_identify.py`：

- System：只读挂载后读 `SystemVersion.plist`。
- Data：根目录标记 `/.refract-slot`，内容是系统编号（旧版本写的是版本号，也认）。加密卷只在 `identify`（deep）里用 `-o protect` 挂载。
- 原机 Data（s2）按约定、基带数据卷按 role 或卷名认，都不挂载。
- 核对结果：`ok`、`unknown`（没标记或加密卷挂不上）、`mismatch`。

**哪些卷写 role**：只有原机那一对卷（s1、s2，覆盖安装时也是）带 System / Data role，装在别的分区的系统一律写 0（`rootfs.set_roles`）。原机 15 按 role 找卷，容器里多出一对就会反复重启。识别分区不看 System / Data role。

refract 的 iOS 开机不看 role，挂哪个卷由设备树卷表的 `vol.fs_spec` 定：14 起内核照它给卷，容器里没有 System role 时也给（`kc.boot_volumes`），`mount` 找 Data 也改问卷表（`rootfs.mount_volumes`），启动容器取第一个卷所在的那个，不找 System role（不改的话，和原机 12 并存时开机第一步 `fsck` 就失败，#197）；13 的内核不读卷表，`mount`、`umount`、`fsck` 直接用 `vol.fs_spec`。J72 上覆盖原机安装的 16 已上机；装在别的分区、和原机并存的还没上机。以前装的系统要重跑 `patch-rootfs` 和 `build` 才换过来。

macOS 例外：它的内核和 `apfs_boot_util` 靠 role 认卷组，装在哪都写。所以 macOS 装在新分区、和原机 15 并存时，原机 15 不能直接开机（见 [j96/macos12.md](j96/macos12.md)）；覆盖原机安装没有这个问题。

删卷用 ramdisk 自带的 `/sbin/apfs_deletefs`，输出 `Successfully deleted fs` 且容器里已没有该卷才算成功。在 Mac 上用同格式的 APFS 容器验证过：删掉中间的卷，其他卷号不变，删掉的号留下空槽。新建卷用 `newfs_apfs -o fsindex` 指定号码，复用空槽还没在设备上跑过。

## 未在设备上验证

`slots snapshot`、按记录的号建卷、`apfs_deletefs`、`identify` / `adopt` 的挂载与标记读写、ECID 读取格式、快照模式下的 SEP 加载。
