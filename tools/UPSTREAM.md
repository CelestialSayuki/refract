# 工具

macOS 安装完整 Xcode（`create_systembag` 使用 iPhoneOS SDK）；Linux 改用 clang/ld64.lld 交叉编译，头文件和链接桩来自 [theos/sdks](https://github.com/theos/sdks) 的 iPhoneOS 16.5 SDK，由 `tools/host/fetch_ios_sdk.py` 下载、核对 SHA-256 后放进 `tools/bin/`（也可用 `REFRACT_IOS_SDK` 指定别的 SDK 目录），不需要 Xcode。然后在仓库根目录运行：

```sh
python3 -m pip install -r requirements.txt
python3 tools/setup.py
```

| 上游 submodule | 用途 | 本地路径 |
| --- | --- | --- |
| [SSHRD_Script](https://github.com/verygenericname/SSHRD_Script) | gaster、irecovery、iBoot64Patcher、KPlooshFinder、sshpass | `tools/SSHRD_Script/Darwin/` |
| [Legacy iOS Kit usbmuxd](https://github.com/g1lbertJB/g1lbertJB) | Linux x86_64 USB multiplexing daemon for ramdisk SSH; GPL-3.0 | `tools/host/vendor/linux/x86_64/usbmuxd-legacykit` |
| [dualra1n](https://github.com/dualra1n/dualra1n) | Linux irecovery（回退来源） | `tools/dualra1n/binaries/Linux/` |
| [gaster](https://github.com/verygenericname/gaster) | DFU 利用与 iBoot 解密，从源码构建 | `tools/SSHRD_Script/Darwin/gaster`、`tools/SSHRD_Script/Linux/gaster` |

gaster 另打 `tools/patches/gaster-a7-cache-flush.patch`：A7 的 payload 写完 SecureROM 和自己的副本后刷 D-cache、失效 I-cache，否则可能执行到旧指令。setup 自动打上并重编，submodule 仍指向上游提交（`.gitmodules` 里 `ignore = dirty`）。另打 `tools/patches/gaster-checkm8-bounded-retries.patch`：给主机端 checkm8 的 setup / spray 两个自旋循环加重试上限，DFU stall 迟迟不来时不再把 CPU 占满，失败后从 RESET 重来（另带 `GASTER_FORCE_STAGES` 调试开关）。`tools/patches/gaster-*.patch` 都会被 setup 按文件名顺序打上。

版本固定在 submodule gitlink，可用 `git submodule status` 查看。setup 只拉取所需工具。dualra1n 使用稀疏检出，仅展开 Darwin、Linux 工具和许可证。

setup 还会下载官方 [checkra1n 0.12.4](https://checkra.in/releases/) DMG，校验 SHA-256 后把用户态提取到 `donors/checkra1n/`，见 `tools/host/fetch_checkra1n.py`。

本机额外工具可放在 `tools/bin/`。

Legacy iOS Kit `usbmuxd` SHA-256: `428b9ae3faa05bdf816266d5e280e83657d79823c3080acf45449e6470b4c16f`。Linux x86_64 的 ramdisk SSH 阶段会临时停止 systemd 的 `usbmuxd.service`、以前台模式启动该二进制，命令退出时终止它并恢复原本处于 active 的系统服务。

## 预编译 Linux 二进制的校验

`tools/host/vendor/linux/x86_64/` 下的预编译二进制会以 root 运行。它们的 SHA-256 记在 `core/vendor.py` 的 `MANIFEST` 里，执行前（usbmuxd、apfs-fuse）和放进 PATH 前（codesign shim 用的 ldid）都会核对，不一致就拒绝执行：

| 文件 | SHA-256 | 源码 |
| --- | --- | --- |
| `apfs-fuse` | `fd497ea3631ad610846ae683bcdbfe31291b6ad0240d6146d572bad2ef1777b7` | sgan81/apfs-fuse @ `66b86bd525e8cb90f9012543be89b1f092b75cf3`（`tools/host/build_apfs_fuse.py`） |
| `ldid` | `5ff5d547213b7a6bb1a8c5de38ca2a754eb13c206d5a1373a4e09b2e29285923` | ProcursusTeam/ldid @ `18255c55405ab1702d8677bf42018eadc76e0b87` + refract 补丁（`tools/host/build_ldid.py`） |
| `usbmuxd-legacykit` | `428b9ae3faa05bdf816266d5e280e83657d79823c3080acf45449e6470b4c16f` | Legacy iOS Kit |

哈希对不上时，`tools/host/build_apfs_fuse.py` / `tools/host/build_ldid.py` 会从固定 commit 重新构建，并把本机产物的哈希记进 `tools/bin/vendor-built.json`（不入库），之后同样放行。换提交进仓库的二进制时，同步更新 `core/vendor.py` 和上表。

Python 依赖（`requirements.txt`）目前只固定版本，没有用 `pip --require-hashes`：各平台 / Python ABI 的 wheel 哈希需要联网从 PyPI 逐个核对后才能写进去。要加时，为每个依赖的所有 wheel 与 sdist 写 `--hash=sha256:…`，并在 `refract_deps.py` 的 pip 命令里加 `--require-hashes`。
