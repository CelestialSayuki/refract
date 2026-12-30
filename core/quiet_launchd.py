"""让 ramdisk 的 launchd 不再在屏幕上刷 failed lookup。

ramdisk 里没有 syslogd、notifyd 这些服务，15 的 launchd 每次有程序来找都打印一行，sh、tar、dropbear 都会触发。
这行由单独一个函数打印，它开头本来就有一种错误不打印，改成全都不打印；查找的结果不变。12 的 launchd 没有这一行，原样不动。
"""
import plistlib
import re
import struct
import sys
import tempfile
from pathlib import Path

from patches.lib.userland import arm64e, macho_patch

from . import log

MESSAGE = b"\0failed lookup\0"
# cmp w6, #0x91；b.eq <函数末尾>
SKIP = re.compile(rb"\xdf\x44\x02\x71([\x00-\xff]{3}\x54)")


def quiet(data):
    """返回改好的内容；没有这行日志的版本返回 None。"""
    if MESSAGE not in data:
        return None
    found = [m for m in SKIP.finditer(data) if m.start() % 4 == 0 and not m[1][0] & 0x1F]
    if len(found) != 1:
        log.die(f"ramdisk 的 launchd 里打印 failed lookup 的地方应当只有一处，找到 {len(found)} 处")
    at = found[0].start() + 4
    distance = ((struct.unpack_from("<I", data, at)[0] >> 5 & 0x7FFFF) ^ 0x40000) - 0x40000    # b.eq 的 imm19，带符号
    out = bytearray(data)
    struct.pack_into("<I", out, at, 0x14000000 | distance & 0x3FFFFFF)
    return bytes(out)


def main(path):
    path = Path(path)
    original = path.read_bytes()
    patched = quiet(original)
    if patched is None:
        return
    with tempfile.TemporaryDirectory() as tmp:
        program, keys = Path(tmp, "launchd"), Path(tmp, "entitlements.plist")
        program.write_bytes(patched)
        keys.write_bytes(plistlib.dumps(arm64e.entitlements(original)))
        macho_patch.sign(program, entitlements=keys, identifier="com.apple.xpc.launchd")
        path.write_bytes(program.read_bytes())
    log.log("ramdisk 的 launchd 不再打印 failed lookup")


if __name__ == "__main__":                           # SSHRD 脚本用：原地改 launchd
    main(sys.argv[1])
