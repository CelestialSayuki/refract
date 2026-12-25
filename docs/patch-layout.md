# 代码结构与新增设备

目标 = 设备 × 系统（如 `n56-ios16`），由 `core/target.py` 合成运行时清单 `ctx.t`；共用 Flow 决定执行阶段。

```text
refract.py               命令行入口（--device 选设备，只有一台时可省略）
gui.py                   网页
core/                    与设备无关的框架
  target.py              设备 × 系统合成清单；当前设备；state/<设备>/；主机工具表
  flow.py                构建、安装、启动的阶段
  patch.py               按目标的 patch_groups 发现补丁、按功能选择、排依赖
  slots*.py              系统记录与分区（原机分区布局取自设备配置）
devices/<设备>.py        机型：硬件、原机系统 native、原机分区 slices、ramdisk、donor 白名单
systems/<系统>.py        系统本身：版本、卷命名、越狱方式、Data 保护
ports/<设备>.py          设备装各系统：donor 来源、patch_groups、hooks、补丁基底、默认功能
patches/
  lib/                   工具库（不注册补丁）：内核 Mach-O 读取、KC 打包、kext 布局与 KC 扩容、代码洞、LSE 陷入模拟、设备树 jsonc、dyld cache 编辑与 DSC 库派生、arm64e 改写、palera1n/Cydia 上游包、systembag
  shared/                跨设备、跨系统的补丁（如 set_roles、kernelcache、apticket）
  system/<系统>/         某系统、与设备无关（如 system/ios15 的越狱用户态与 launchd 合成器、system/macos12）
  device/<SoC>/          同 SoC 多机型共用（t7000 = A8：N56、N61；t7001 = A8X：J81）：移植算法与补丁；机型数值在 models/<机型>.py，适配同 SoC 新机型先加这个文件
  device/<设备>/         某设备、与系统无关：只放机型自己的东西（如 donor 白名单、机型文件）
  device/<SoC>/<系统>/   SoC × 系统：内核移植、该系统上的设备适配；ios15/hooks.py 是 15 插进通用流程的步骤
state/<设备>/            本机状态（不进 Git）：<ECID>/<标记>/ 下是随刷机作废的分区记录、IM4M、donor 快照、LLB 备份（core/generation.py）
docs/<设备>/             设备文档（README.md）与各系统结论（<版本>.md）
```

## 补丁组

补丁组目录按 `ibss/`、`ibec/`、`kc/`、`dt/`、`rootfs/` 分层放注册叶子（`Patch` 子类），`impl/` 放实现。目标只加载 `patch_groups` 列出的组，按 `shared` → `system/<系统>` → `device/<SoC>` → `device/<设备>` → `device/<SoC>/<系统>` 组合（没有的组不写），同名 impl 脚本取后面的组。补丁放在能放的最通用的一层：不依赖本机材料与 donor 的进 `shared` 或 `system`，只和机型有关的进 `device/<设备>`，两者都绑的才进组合层。补丁 ID 按功能命名（如 `kc.audio`），依赖与顺序由 `requires`、`after` 描述；共享组里的补丁只适用部分系统时用 `versions` 声明。目录都是命名空间包，不写 `__init__.py`。

rootfs 的 overlay/finalize 补丁若整文件替换或删除系统卷上的文件，用 `replaces(ctx)` 声明这些路径（整目录覆盖用 `core.patch.files_under`）；写系统（stream）时跳过它们，不先写原版再覆盖。底座写入用 `deploy_path(..., skip=stream_skip(ctx, 前缀))`。

实现要定位仓库根目录时向上找 `core/target.py`，不要写死 `parents[N]`，目录挪动时才不会断。

## 钩子

某个组合在通用阶段里需要额外步骤时，在组合配置写 `hooks`（模块路径），core 在固定时机调用其中的同名函数，没有就跳过：`before_stage`、`build_before_rootfs`、`before_system_write`、`before_protected_create`、`data_created`、`volumes_selected`、`save_layout`、`restore_layout`、`kernel_built`、`boot_manifest`；iOS 15 的 launchd 合成器还会调 `launchd_transforms`（设备的 launchd 变换）和 `launchd_audit`（合成后审计）。core 里不写某个版本、某台设备的判断。

## 新增设备

1. `devices/<设备>.py`：硬件、原机最后一个系统（IPSW、build、iBSS/iBEC 解密件路径）、原机分区、ramdisk、donor 白名单模块。
2. `ports/<设备>.py`：每个要装的系统一项，写 donor IPSW、`patch_groups`、补丁基底和默认功能。新的 IPSW 在 `ports/ipsw_sources.py` 登记官方地址、sha256 和大小后会自动下载，没登记的要用户自己放进 `ipsw/`。
3. `patches/device/<设备>/`（及 `<设备>/<系统>/`）：该设备的补丁组。`shared`、`system/<系统>` 直接写进 `patch_groups` 复用；跨设备通用的工具提到 `patches/lib/`。
4. 新系统版本另加 `systems/<系统>.py`。
5. `docs/<设备>/README.md`：所需 IPSW、各系统可用功能；主 README 的设备表加一行。

```sh
python3 refract.py --device n56 list --target n56-ios16
python3 -m unittest discover -s core
```

`tools/` 放上游工具、环境初始化及调试入口。
