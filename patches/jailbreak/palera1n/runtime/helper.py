"""编译放到设备上跑的小程序：iOS 12 起、只链 libSystem 的存根、ARMv8.0 指令，ad-hoc 签名。"""
from pathlib import Path
import struct
import subprocess
import sys

from core.context import REPO
from core.iosbuild import ios_sdk

ENTITLEMENTS = Path(REPO) / "patches/jailbreak/palera1n/runtime/runtime.entitlements"
LIBSYSTEM = Path(REPO) / "patches/jailbreak/palera1n/runtime/libSystem.tbd"            # 几个小程序共用的最小存根


def inspect(path):
    """只许是 iOS 12 起、只依赖 libSystem、不含 ARMv8.1 以后指令的 arm64 程序。"""
    from capstone import Cs, CS_ARCH_ARM64, CS_MODE_LITTLE_ENDIAN
    data = Path(path).read_bytes()
    magic, cpu, subtype, kind, count, total, _, _ = struct.unpack_from('<8I', data)
    if (magic, cpu, kind) != (0xfeedfacf, 0x100000c, 2) or subtype & 0xff == 2:
        raise ValueError('小程序 要是普通的 arm64 iOS 程序')
    position, libraries, minimum, text = 32, [], None, []
    for _ in range(count):
        cmd, size = struct.unpack_from('<II', data, position)
        if size < 8 or position + size > 32 + total:
            raise ValueError('小程序的 Mach-O 命令损坏')
        if cmd == 0xc:
            offset = struct.unpack_from('<I', data, position + 8)[0]
            libraries.append(data[position + offset:position + size].split(b'\0')[0].decode())
        elif cmd == 0x25:
            minimum = struct.unpack_from('<I', data, position + 8)[0]
        elif cmd == 0x32:
            platform, minimum = struct.unpack_from('<II', data, position + 8)
            if platform != 2:
                raise ValueError('小程序不是 iOS 真机程序')
        elif cmd == 0x19:
            nsections = struct.unpack_from('<I', data, position + 64)[0]
            for i in range(nsections):
                at = position + 72 + i * 80
                name, segment, va, length, offset = struct.unpack_from('<16s16sQQI', data, at)
                if name.split(b'\0')[0] == b'__text':
                    text.append((va, data[offset:offset + length]))
        position += size
    if minimum != 0xc0000 or libraries != ['/usr/lib/libSystem.B.dylib']:
        raise ValueError('小程序的最低系统或依赖变了')
    forbidden = ('cas', 'swp', 'ldadd', 'ldclr', 'ldeor', 'ldset', 'ldsmax', 'ldsmin',
                 'ldumax', 'ldumin', 'stadd', 'stclr', 'steor', 'stset', 'ldapr',
                 'paci', 'pacd', 'auti', 'autd', 'braa', 'brab', 'blraa', 'blrab',
                 'retaa', 'retab', 'xpaci', 'xpacd', 'bti')
    decoder = Cs(CS_ARCH_ARM64, CS_MODE_LITTLE_ENDIAN)
    if not text:
        raise ValueError('小程序没有代码段')
    for va, code in text:
        if any(ins.mnemonic.startswith(forbidden) for ins in decoder.disasm(code, va)):
            raise ValueError('小程序里有 ARMv8.1 以后的指令')
    return dict(architecture='arm64/ARMv8-A', min_ios='12.0', libraries=libraries,
                arm_executed=False, kernel_rw_supplied=False, paleinfo_fd_supplied=False)


def build(source, stub, output, identifier, *options):
    """source 编成 output。stub：libSystem 的 .tbd；options：另加的编译参数。返回 inspect 的结果。"""
    output = Path(output)
    output.parent.mkdir(parents=True, exist_ok=True)
    if sys.platform == "darwin":
        sdk = subprocess.check_output(["xcrun", "--sdk", "macosx", "--show-sdk-path"], text=True).strip()
        clang = ["xcrun", "--sdk", "macosx", "clang", "-target", "arm64-apple-ios12.0", "-Wno-incompatible-sysroot"]
        linker = []
    else:
        sdk, clang = ios_sdk(), ["clang", "-target", "arm64-apple-ios12.0"]
        linker = ["-fuse-ld=lld"]
    obj = output.with_suffix(".o")
    subprocess.run([*clang, "-isysroot", sdk, "-Wno-deprecated-declarations", "-march=armv8-a",
                    "-O2", "-Wall", "-Wextra", "-Werror", *options, "-c", str(source), "-o", str(obj)], check=True)
    subprocess.run([*clang, *linker, "-nostdlib", str(obj), str(stub), "-Wl,-e,_main", "-Wl,-platform_version,ios,12.0,12.0",
                    "-o", str(output)], check=True)
    facts = inspect(output)
    subprocess.run(["codesign", "-s", "-", "-f", "--timestamp=none", "--digest-algorithm=sha256", "--identifier", identifier,
                    "--generate-entitlement-der", "--entitlements", str(ENTITLEMENTS), str(output)], check=True, capture_output=True)
    subprocess.run(["codesign", "--verify", "--strict", str(output)], check=True, capture_output=True)
    output.chmod(0o755)
    return facts
