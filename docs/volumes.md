# 系统与分区：多系统安装与启动

网页：主界面顶部的“系统”下拉，加上“系统与分区”弹窗（旧地址 `/volumes` 会跳过来）。命令行：`n56patcher.py <阶段> --system <编号>` 与 `n56patcher.py slots <动作>`。

## 系统记录

设备上装的每个系统记一条（`state/volumes.json`）：

- 编号：`版本-序号`，如 `15-1`。同一版本可以装多份（比如 `15-1` rootless、`15-2` rootful）。
- System / Data 分区号。
- 卷名：新装的是 `System<编号>` / `Data<编号>`；认领的沿用设备上的原名。
- 配置：feature、越狱方式、Data 加密、boot-args。构建、启动、重建都用它，和界面上当时勾了什么无关。
- 状态：是否已装、启动包输入哈希、是否过期。

编号和分区号都取最小空号：删掉 `15-1`（s4/s5）后，下次新建还是 `15-1`，分区还是 s4/s5。

分区内容（`content`）单独记录分区上实际放着什么（`12 Sys`、`15-1 Data`、空）。donor 门禁看的是它。

## 分区规则

| 分区 | 给系统用 | 格式化 | 删除 |
|---|---|---|---|
| s1（原机 12 System） | 可以做 System，需要 donor 快照 | 可以，需要 donor 快照 | 禁止（删系统时只清空） |
| s2（原机 12 Data） | 禁止 | 可以 | 禁止 |
| s3（基带） | 禁止 | 禁止 | 禁止 |
| 其他 | 可以 | 随系统 | 随系统成对删除 |

## 安装

```sh
python3 n56patcher.py slots identify             # 读设备分区（新系统分配分区以它为准）
sudo python3 n56patcher.py all --system new:15   # 新建并装一个 iOS 15，分区取最小空号
sudo python3 n56patcher.py all --system new:15 --slices 6/7 --jailbreak-mode rootful
```

网页里：顶部选“新建 iOS …”，执行写盘阶段时，本次还没读过分区就先进 ramdisk 读；读完在阶段卡片上确认 System/Data 分区与 Data 加密，点“确认分区并执行”才建记录并开始写盘。

`volumes` 阶段：设备上已有的卷，名字必须是这个系统的（s1 除外），否则拒绝；Data 删卷重建（加密 Data 的卷密钥由 systembag 保护，只清空文件解不开），缺的卷按记录里的号新建，System 删卷后按原号原名重建（不用 rm，快照一并释放）。iOS 15 只在这里新建的 Data 卷上创建 systembag。`--keep-data`（实验性，未在设备上验证）保留 Data。

记账在各阶段完成时自动做：`patch-rootfs` 写完补丁和 Data 上的系统编号标记后记为已装；`build` / `boot` 按 `boot.json` 记下启动包哈希。端到端、分步、`slots install` 结果相同。

## 配置与启动

- 已有系统：`--features` / `--with` / `--without` / `--jailbreak-mode` / `--bootargs` 会记进它的配置（`--dry-run` 或另指 `--workdir` 时只在本次生效）。网页里在选项抽屉改，自动保存到当前系统。
- 已装系统的 Data 加密由卷决定，不能改。
- 配置变了启动包就过期；`boot` 发现启动包与配置不符会先重建。
- 启动：`n56patcher.py boot --system 15-1`，或网页“启动系统”卡片里选。原机 12：`slots boot 12`。
- 启动时 iBEC 起来后显示 N56 原版开机 logo（`setpicture 0x5`：0x4 让 iBoot 按机身颜色反色，白色机器白底黑苹果）。

## 开机方式（LLB）

`n56patcher.py llb status|dfu|restore`（需要 ramdisk）：

- `dfu`：把 LLB 位置换成 logo（同一张 ticket、类型不对），SecureROM 加载失败落进 DFU，开机默认进 DFU，不用按键。之后 `boot` 发现设备在 ramdisk 且 LLB 是 logo 时会自动重启等 DFU。
- `restore`：写回原版 LLB，正常开机进原机 iOS 12。
- 原版 LLB 备份在 `state/llb/<ECID>/llb.img4`，每次读到原版都会更新（刷机后 ticket 会变）。
- 端到端可用 `all --llb dfu|restore` 在启动前设置，网页里是“装完后的开机方式”。
- 写入还没在设备上成功过：上次被内核拒绝打开 `/dev/disk2`，补了 `disk-device-access` 授权后未再验证。

## 删除、认领、格式化

- `slots delete <编号>`：只删卷名与记录一致的卷（s1 只清空），然后删记录和 `build/systems/<编号>`。没装过、设备上也没有它的卷时只删记录。
- `slots adopt <版本> sN sM`：认领设备上已装、没有记录的系统。检查 System 版本，给 Data 写新编号标记；配置按目标默认，标为“配置未知”，启动前会重建启动包。
- `slots format sN`：清空分区内容（文件级）。用到它的系统变成未装。

## 设备身份与 donor 快照

- 设备 ID 是 ECID，自动读取：DFU 阶段用 `irecovery -q`，ramdisk 内用 `ioreg -p IODeviceTree -k unique-chip-id`。第一次读到时写入记录，之后不一致就拒绝，用 `slots rebind-device` 改绑。
- 写盘前核对身份。
- 覆盖 s1 之前必须有 donor 快照（`slots snapshot`，存 `state/donors/<ECID>/`，白名单见 `patches/shared/donor_whitelist.py`）。12.5.8 rootfs 里没有 `Mav10` 基带固件、`factorydata`、`sep-firmware.img4`，只能从设备拿。

## 分区识别

都用 `core/volume_identify.py`：

- System：只读挂载后读 `SystemVersion.plist`。
- Data：根目录标记 `/.n56-slot`，内容是系统编号（旧版本写的是版本号，也认）。加密卷只在 `identify`（deep）里用 `-o protect` 挂载。
- s2、s3 按约定，不挂载。
- 核对结果：`ok`、`unknown`（没标记或加密卷挂不上）、`mismatch`。

不用 role 判断：`newfs_apfs` 建卷检查角色唯一，但 `set_roles` 直接改超级块绕过了检查。

删卷用 ramdisk 自带的 `/sbin/apfs_deletefs`，输出 `Successfully deleted fs` 且容器里已没有该卷才算成功。在 Mac 上用同格式的 APFS 容器验证过：删掉中间的卷，其他卷号不变，删掉的号留下空槽。新建卷用 `newfs_apfs -o fsindex` 指定号码，复用空槽还没在设备上跑过。

## 未在设备上验证

`slots snapshot`、按记录的号建卷、`apfs_deletefs`、`identify` / `adopt` 的挂载与标记读写、ECID 读取格式、快照模式下的 SEP 加载、`--keep-data`。
