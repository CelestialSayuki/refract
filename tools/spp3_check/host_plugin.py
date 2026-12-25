#!/usr/bin/env python3
"""把改写层里的 AudioDSP 改成能在 Apple Silicon Mac 的普通 arm64 进程里加载的副本，给 spp3_check 出对照表用：host_plugin.py <AudioDSP> <输出>。

改两处：架构标记 arm64e → arm64（指令在改写层里已经没有 PAC 了）；全部导入改弱绑定（新系统去掉了几个用不到的符号）。再 ad-hoc 重签。
产物是 Apple 的程序，不能提交，也不要拷到 iPad：iPad 上直接用系统里的那份。
"""
import struct
import subprocess
import sys


def main(source, dest):
    data = bytearray(open(source, "rb").read())
    if struct.unpack_from("<I", data, 0)[0] != 0xFEEDFACF:
        raise SystemExit("要薄的 64 位 Mach-O")
    struct.pack_into("<I", data, 8, 0)
    at = 32
    for _ in range(struct.unpack_from("<I", data, 16)[0]):
        command, size = struct.unpack_from("<II", data, at)
        if command == 0x80000034:                                   # LC_DYLD_CHAINED_FIXUPS
            fixups, = struct.unpack_from("<I", data, at + 8)
            _, _, imports, _, count, kind = struct.unpack_from("<6I", data, fixups)
            if kind not in (1, 2):
                raise SystemExit(f"没见过的导入表格式 {kind}")
            for i in range(count):
                p = fixups + imports + i * 4 * kind
                struct.pack_into("<I", data, p, struct.unpack_from("<I", data, p)[0] | 0x100)
        at += size
    with open(dest, "wb") as out:
        out.write(data)
    subprocess.run(["codesign", "-f", "-s", "-", dest], check=True)


if __name__ == "__main__":
    if len(sys.argv) != 3:
        raise SystemExit(__doc__)
    main(*sys.argv[1:])
