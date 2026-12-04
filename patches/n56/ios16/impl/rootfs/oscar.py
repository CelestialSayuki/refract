"""将 J96 19H422 的 oscard 和 N56 固件移植到 System16。

oscard 注册监听后主动查询 AppleOscarFirmware，并继续处理 IOKit 事件和故障上报。

"""
import plistlib
import struct
import subprocess
import tempfile
from pathlib import Path

from patches.n56.ios16.impl.rootfs.common import OUT, REPO, personalized_preboot, put, sign

J96_IPSW = REPO / "ipsw/iPad_64bit_TouchID_15.8.8_19H422_Restore.ipsw"
FIRMWARE = "usr/standalone/firmware/oscar/coremotion-oscar2-iphone7.image"
DAEMON = "usr/libexec/oscard"
PLIST = "System/Library/LaunchDaemons/com.apple.oscard.plist"
FILES = (DAEMON, FIRMWARE, PLIST)

# 19H422 oscard 的 __TEXT 文件偏移。
TEXT_SECTION = 0xB0
TEXT_START = 0x2398
MAIN_DISPATCH = 0x2984
FIND_FIRMWARE = 0x2F64  # 原 XPC listener，查找并处理 AppleOscarFirmware。
DISPATCH_MAIN = 0x3824


def _branch(source, destination, *, link=False):
    opcode = 0x94000000 if link else 0x14000000
    return struct.pack("<I", opcode | (((destination - source) // 4) & 0x3FFFFFF))


def patch_cold_start(source):
    data = bytearray(source)
    name, segment, address, size, offset = struct.unpack_from("<16s16sQQI", data, TEXT_SECTION)
    if (name.rstrip(b"\0"), segment.rstrip(b"\0"), address, size, offset) != (
            b"__text", b"__TEXT", 0x100000000 + TEXT_START, 0x11F8, TEXT_START):
        raise ValueError("oscard 的 __text 与 19H422 布局不匹配")
    if data[MAIN_DISPATCH:MAIN_DISPATCH + 4] != _branch(MAIN_DISPATCH, DISPATCH_MAIN, link=True):
        raise ValueError("oscard 主循环调用点不匹配")

    # 用 __text 前的对齐空间，保留原有函数地址和主循环的栈帧。
    stub = TEXT_START - 8
    if any(data[stub:TEXT_START]):
        raise ValueError("oscard 的启动桩空间已占用")
    data[stub:TEXT_START] = _branch(stub, FIND_FIRMWARE, link=True) + _branch(stub + 4, DISPATCH_MAIN)
    data[MAIN_DISPATCH:MAIN_DISPATCH + 4] = _branch(MAIN_DISPATCH, stub)
    struct.pack_into("<QQI", data, TEXT_SECTION + 32, address - 8, size + 8, stub)
    return data


def _extract():
    with tempfile.TemporaryDirectory() as tmp:
        pattern = "^(" + "|".join(f.replace(".", r"\.") for f in FILES) + ")$"
        subprocess.run(["ipsw", "extract", "--files", "--pattern", pattern, "-o", tmp, str(J96_IPSW)],
                       check=True, capture_output=True)
        root = next(Path(tmp).iterdir())
        return {f: (root / f).read_bytes() for f in FILES}


def _boot_job(data):
    config = plistlib.loads(data)
    config["RunAtLoad"] = True
    return config


def job():
    """启动 oscard 并订阅固件加载、故障上报事件。"""
    src = OUT / "oscar" / "com.apple.oscard.plist"
    if not src.exists():
        build()
    return _boot_job(src.read_bytes())


def build(root=OUT):
    out = root / "oscar"
    out.mkdir(parents=True, exist_ok=True)
    files = _extract()
    (out / "oscard").write_bytes(patch_cold_start(files[DAEMON]))
    (out / "coremotion-oscar2-iphone7.image").write_bytes(files[FIRMWARE])
    (out / "com.apple.oscard.plist").write_bytes(plistlib.dumps(_boot_job(files[PLIST])))
    cdhash = sign(out / "oscard")
    (root / "oscar.cdhashes").write_text(cdhash + "\n")
    return cdhash


def deploy(ctx, rd, mnt, out=OUT):
    out = out / "oscar"
    # iOS 16 开机后用个性化 Preboot 里的目录覆盖 /usr/standalone/firmware，两处都放。
    for dest in (FIRMWARE, f"{personalized_preboot(ctx)}/{FIRMWARE}"):
        put(rd, out / Path(FIRMWARE).name, f"{mnt}/{dest}", 0o644)
    put(rd, out / "oscard", f"{mnt}/{DAEMON}")
