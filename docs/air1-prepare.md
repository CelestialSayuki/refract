# iPad Air 1 · offline model data for iPadOS 17 and 18

This change targets [Refract](https://github.com/CelestialSayuki/refract) 1.1.0, revision `933fab3e1e6814803d1d752fee52be96c3b5d831`. It adds a local preparation command. It cannot install an OS, boot an iPad or enable cellular service. The four profiles are separate from `PORTS` and the slot manager.

| Target | iPad Air 1 | Candidate donor | Release |
| --- | --- | --- | --- |
| `j71-ios17` | J71 Wi-Fi · iPad4,1 | [J71b · iPad7,5](https://ipsw.me/download/iPad7,5/21H472) | 17.7.12 · 21H472 |
| `j72-ios17` | J72 Cellular · iPad4,2 | [J72b · iPad7,6](https://ipsw.me/download/iPad7,6/21H472) | 17.7.12 · 21H472 |
| `j71-ios18` | J71 Wi-Fi · iPad4,1 | [J171 · iPad7,11](https://ipsw.me/download/iPad7,11/22H401) | 18.7.13 · 22H401 |
| `j72-ios18` | J72 Cellular · iPad4,2 | [J172 · iPad7,12](https://ipsw.me/download/iPad7,12/22H401) | 18.7.13 · 22H401 |

The source tree already names build 21H472. Build 22H401 is a separate candidate selected for this change. The native system for both boards is iOS 12.5.8 (16H88). Wi-Fi and cellular variants share an IPSW for each release, but the selected board and model files differ.

## Run from the project root

Python 3.10 or newer is enough for the profile, archive and directory checks. No iPad, network connection or administrator privileges are needed.

```sh
python3 refract.py prepare
python3 refract.py prepare --target j71-ios17
python3 refract.py prepare --target j72-ios18 --json
python3 -B -m unittest core.test_prepare
```

### Check a local IPSW

Use the exact filenames printed for the target. With no output argument, the command verifies the donor IPSW and also checks the native IPSW if present. It compares the whole archive's SHA-256 with the recorded value and checks the build, release, product and board identity. It lists the OS and any SystemOS and AppOS images from that identity. No images are mounted during this check.

```sh
python3 refract.py prepare --target j71-ios17 --ipsw-dir ipsw
python3 refract.py prepare --target j72-ios18 --ipsw-dir ipsw --json
```

### Prepare model files

When both local IPSWs contain directly readable OS images, the following command temporarily extracts the two OS images beside the output and mounts them read-only using Refract's macOS or Linux image reader. Linux needs a working apfs-fuse installation. Leave enough disk space for both expanded images. The output path must be new and its parent directory must exist.

```sh
python3 refract.py prepare --target j71-ios17 --ipsw-dir ipsw --output j71-17-data.zip
```

An AEA-wrapped OS image can only be indexed here. For already readable system folders, use the native root first and the donor root second. Each root should contain `System/Library/CoreServices/SystemVersion.plist`. Directory mode checks those versions and the board files. It cannot verify the original archives. Omit `--output` for a dry run.

```sh
python3 refract.py prepare --target j72-ios18 --roots /path/to/native /path/to/donor --output j72-18-data.zip
```

### Inspect the output

The ZIP contains `profile.json` with provenance, file hashes and missing optional paths. The `overlay/` directory holds candidate configuration data. Keep the output private, since it may contain files from your system images.

- The memory table uses the newer system's service defaults and imports the native 1 GB values through Refract's existing Jetsam merge routine. A missing table, wrong build or unsupported schema stops generation.
- Touch and thermal settings come from the selected iPad Air board. Thermal data is included only when a matching destination layout is present.
- The media tables use the newer board's directory structure. Volume and media validation settings come from the original iPad. Missing optional files appear in the report.
- No kernel, drivers, boot images, cellular firmware, device tickets or credentials are included. No device state or installation slots change.

## What remains unverified

Refract's [J72 notes](j72/15-17.md) describe offline A7 driver work for 17. The supplied revision lacks a working full system port for 17 and an equivalent A7 driver set for 18. These profiles do not establish kernel, display, GPU, touch, audio, Wi-Fi or modem compatibility. Tests use synthetic archives and directory trees with simulated mounts. Real firmware layouts, memory behavior and hardware have not been tested.

## 中文摘要

仅支持在本地准备机型配置，不能安装、启动或使用蜂窝网络。运行 `python3 refract.py prepare` 列出四个目标。可用 `--ipsw-dir ipsw` 校验本地固件，或用 `--roots 原机系统目录 新版系统目录` 读取已有文件。加 `--output 机型数据.zip` 生成配置包。AEA 封装的镜像只读清单。测试使用合成数据，未验证真实固件和硬件。
