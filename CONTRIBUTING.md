# 参与开发

欢迎贡献新设备、新系统和修复。环境搭建见 [README](README.md)，代码结构与新增设备的步骤见 [docs/patch-layout.md](docs/patch-layout.md)。

## 结构约定

- 目标 = 设备 × 系统。机型写在 `devices/`，系统写在 `systems/`，设备装各系统的移植配置写在 `ports/`，补丁写在 `patches/`（分层见 `docs/patch-layout.md`）。
- `core/` 与设备、系统无关，不写某台设备或某个版本的判断。某个系统需要额外步骤时，在 `systems/` 的 `hooks` 指向的模块里实现，core 在固定时机调用。
- 补丁组按设备的芯片和系统自动组合；确实跨设备通用的工具才提到 `patches/lib/`。不要预先拆出用不到的层。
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
python refract.py compare --target n56-ios16          # 和 origin/master 各离线建一次，列出内核、设备树哪里变了
```

- 改了补丁或构建流程：对受影响的目标跑 `refract.py build`。重构类改动要保证没改补丁的目标，启动组件与改动前逐字节一致（内核、设备树用 `refract.py compare` 查；16 的 TrustCache 头部含随机 UUID，比对时跳过这 16 字节）。
- 改了设备上的行为：要有上机结果，或者说明为什么没上机。没有证据链时不要反复改补丁让人进 DFU 试。
- 内核 panic 不一定留在 NVRAM 或 Data 卷里，复现前先开串口采集（`refract.py serial`，网页界面开着时会自动采集）。

仓库没有自动测试：真正的验证要靠完整 IPSW 构建和上机，CI 做不了，请在本地跑完再提 PR。单元测试只覆盖容易误删分区、损坏设备或丢数据的地方和关键算法，不必为凑覆盖率补测试。

## 不能提交的内容

- Apple 固件：IPSW、DMG、从固件里提取或解密的文件（KC、iBoot、SEP、dyld cache 等）。构建时从用户自己的 IPSW 生成。
- `state/` 里的任何东西：IM4M、keybag、激活记录、donor 快照，以及 ECID、序列号、IMEI 等个人设备信息。
- 密钥、证书、密码。

`.gitignore` 已覆盖常见路径，提交前请再看一眼 `git status`。

## 署名与宣传

你写的代码是你的成果，欢迎发帖、录视频展示。公开展示在 Refract 上做出来的东西时，请做到：

- 写明项目名 Refract，并附上仓库链接 `https://github.com/CelestialSayuki/refract`。
- 只说自己做的那部分。项目里已有的功能和其他贡献者的工作，不要说成自己的；“首发”“首个”之类的说法要属实。
- 不要挂到无关项目名下。只标别的项目、不提 Refract，会让人以为成果出自那里。

**明知是 Refract 的成果，却刻意不提 Refract、归到别的项目名下，或把别人的工作说成自己的，是对项目和所有贡献者的不尊重。维护者不会合并这样做的人提交的 PR，无论贡献多大，以后的也一样。** 无心漏写的，补上就好。

这是本项目接受贡献的条件，不影响任何人按 GPL-3.0 使用、修改和分发代码的权利。

> **English:** When you publicly show work built on Refract, name the project, link this repository, and claim only what you did. PRs from anyone who knowingly hides Refract, credits its work to another project, or passes off others' work as their own will not be merged, now or in the future, however large the contribution. Honest omissions just need a correction. This does not limit your rights under GPL-3.0.

## 提交与文档

- 提交信息格式：`类型(范围): 说明`，例如 `feat(ios16): 接入接近传感器`、`fix(slots): 清空分区改为删卷重建`。类型用 `feat`、`fix`、`refactor`、`docs`、`chore`。
- 现有文档和注释用简体中文，新内容请保持一致。
- 每台设备一份主文档 `docs/<设备>/README.md`，每个系统一份结论 `docs/<设备>/<版本>.md`。新结论用几句话写进对应文档，不另建过程记录、计划或交接文档。

## 发版

发 release 之前先改 `VERSION` 并提交，再在这个提交上打 `v<版本号>` tag。之后的 nightly 按下一个版本号命名（末位 +1）。

提交代码即表示你同意以 [GPL-3.0](LICENSE) 授权你的贡献。
