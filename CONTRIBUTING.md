# 参与开发

欢迎贡献新设备、新系统和修复。环境搭建见 [README](README.md)，代码结构与新增设备的步骤见 [docs/patch-layout.md](docs/patch-layout.md)。

## 结构约定

- 目标 = 设备 × 系统。机型写在 `devices/`，系统写在 `systems/`，设备装各系统的移植配置写在 `ports/`，补丁写在 `patches/<设备>/`。
- `core/` 与设备、系统无关，不写某台设备或某个版本的判断。某个组合需要额外步骤时，在 `ports/` 的 `hooks` 模块里实现，core 在固定时机调用。
- 能复用别的设备的补丁组时，直接写进 `patch_groups`；确实跨设备通用的实现才提到 `patches/lib/`。不要预先拆出用不到的层。
- 实现里定位仓库根目录时，向上找 `core/target.py`，不写死 `parents[N]`。
- 新增第三方 Python 依赖时，在 `requirements.txt` 固定版本，并保证 Python 3.10 可用。上游工具作为 submodule 放在 `tools/`，固定提交，并登记到 [tools/UPSTREAM.md](tools/UPSTREAM.md)。

## 设备安全

本项目会直接写设备分区，改动下面这些地方要格外小心，并在 PR 里说明：

- 分区与卷操作（`core/slots*.py`、`core/installation.py`、`core/ramdisk.py`）：不碰原机分区（设备配置 `slices` 里的系统、数据、基带）。清空分区用删卷后按原号原名重建，不用 `rm -rf`。
- LLB、NVRAM、启动链：写之前要有可以恢复的备份。
- 设备端格式（如 `/.refract-slot`、objc 选择子注册的段名与标记、越狱 bootstrap 的部署路径）改名后，已装的系统要重装才能对上；不保留旧名兼容。

只保留能防止损坏设备的检查，不要为普通错误再加闸门。

## 验证

```sh
python -m unittest discover -s core
python refract.py list --target n56-ios16             # 查看该目标选中的补丁，不碰设备
```

- 改了补丁或构建流程：对受影响的目标跑 `refract.py build`。重构类改动要保证没改补丁的目标，启动组件与改动前逐字节一致（16 的 TrustCache 头部含随机 UUID，比对时跳过这 16 字节）。
- 改了设备上的行为：要有上机结果，或者说明为什么没上机。没有证据链时不要反复改补丁让人进 DFU 试。
- 内核 panic 不一定留在 NVRAM 或 Data 卷里，复现前先开串口采集（`tools/boot_with_serial.py`）。

CI 会在 Python 3.10 和最新版本上跑编译检查和单元测试。构建和上机需要本地固件和设备，CI 做不了。

## 不能提交的内容

- Apple 固件：IPSW、DMG、从固件里提取或解密的文件（KC、iBoot、SEP、dyld cache 等）。构建时从用户自己的 IPSW 生成。
- `state/` 里的任何东西：IM4M、keybag、激活记录、donor 快照，以及 ECID、序列号、IMEI 等个人设备信息。
- 密钥、证书、密码。

`.gitignore` 已覆盖常见路径，提交前请再看一眼 `git status`。

## 提交与文档

- 提交信息格式：`类型(范围): 说明`，例如 `feat(ios16): 接入接近传感器`、`fix(slots): 清空分区改为删卷重建`。类型用 `feat`、`fix`、`refactor`、`docs`、`chore`。
- 现有文档和注释用简体中文，新内容请保持一致。
- 每台设备一份主文档 `docs/<设备>/README.md`，每个系统一份结论 `docs/<设备>/<版本>.md`。新结论用几句话写进对应文档，不另建过程记录、计划或交接文档。

提交代码即表示你同意以 [GPL-3.0](LICENSE) 授权你的贡献。
