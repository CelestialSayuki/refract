"""16.7.16 mobileactivationd 的 UIK 改用 SEA 引用密钥（15 rootfs/activation_legacy_sep 的 16 版）。

N56 的 12 SEP 不支持系统 UIK：bump/commit 走静态链入的 aks_system_key_operation(2, op)（0x1000908bc，
最后是 AppleKeyStore sel 43），串口里 sel 43 返回 e00002e6；取 UIK 走 SecKeyCopySystemKey(2/3)。
改法与 15 相同：
- 5 处 UIK 调用（建激活请求 bump、storeUCRT commit、注销 bump+commit、UCRT 修复 bump）把
  mov w0,#2 改成 mov w0,#-2，bl aks_system_key_operation 改成 bl SecKeyCopySystemKey 存根（op 仍在 x1）；
- 加载 /usr/lib/refract-mobileactivation.dylib（activation_uik.m）：构造函数把主程序 __got 里
  SecKeyCopySystemKey 一槽换成适配函数，type 2/3 与 -2 走 Library/uik/refract-*.key 里的 SEA 引用密钥。
  16 自带的 legacy UIK 路径只认 Library/uik/uik.pem，我们不建这个文件，不会触发。
type 9（DAK，设备证书）照 15 不管，失败只记日志。

"""
import hashlib
import struct
import subprocess
from pathlib import Path
from typing import NamedTuple

from core.patch import Patch
from patches.system.ios16.impl.rootfs.common import put, sign, source, system
from patches.lib.epitaxy import isa

PATH = "usr/libexec/mobileactivationd"
SOURCE_SHA256 = "bacffe352e6768c47615ccf5a6823ba0d48984ead504e59dbce48cb4733e4a58"
LIBRARY = "usr/lib/refract-mobileactivation.dylib"
BASE = 0x100000000
AKS_SYSTEM_KEY_OPERATION = 0x1000908BC
SECURITY_STUB = 0x1001BFA84          # SecKeyCopySystemKey 存根（ldr x16, [0x100214260]）
MOV_W0_2, MOV_W0_M2 = 0x52800040, 0x12800020
UIK_CALLS = (0x100042F80, 0x1000070AC, 0x100021124, 0x100021164, 0x10002C948)


def _word(data, va):
    return struct.unpack_from("<I", data, va - BASE)[0]


def _add_library(data, library=LIBRARY):
    """末尾加一条 LC_LOAD_DYLIB；已有导入的序号不变。"""
    count, size = struct.unpack_from("<II", data, 16)
    name = ("/" + library).encode() + b"\0"
    length = (24 + len(name) + 7) & ~7
    command = struct.pack("<6I", 0xc, length, 24, 0, 0x10000, 0x10000) + name
    command += bytes(length - len(command))
    text = data.find(b"__text\0\0\0\0\0\0\0\0\0\0__TEXT")
    first = struct.unpack_from("<I", data, text + 48)[0]
    end = 32 + size
    if end + length > first or any(data[end:end + length]):
        raise ValueError(f"Mach-O 头部没有空间加入 /{library}")
    data[end:end + length] = command
    struct.pack_into("<II", data, 16, count + 1, size + length)


class Site(NamedTuple):
    """一个系统版本的 mobileactivationd：原件、两个函数、UIK 调用点。"""
    build: str
    sha256: str
    operation: int          # aks_system_key_operation
    stub: int               # SecKeyCopySystemKey 存根
    calls: tuple
    w0: int                 # mov w0,#2 在 bl 前多少字节；mov w1 紧跟其后


IOS16 = Site("20H392", SOURCE_SHA256, AKS_SYSTEM_KEY_OPERATION, SECURITY_STUB, UIK_CALLS, 16)


def patch_data(source, site=IOS16):
    if hashlib.sha256(source).hexdigest() != site.sha256:
        raise ValueError(f"mobileactivationd 不是 {site.build} 原件")
    data = bytearray(source)
    for call in site.calls:
        if _word(data, call) != isa.bl(call, site.operation) or _word(data, call - site.w0) != MOV_W0_2 \
                or (_word(data, call - site.w0 + 4) & ~(3 << 5)) != 0x52800001:     # mov w1, #1/#2
            raise ValueError(f"UIK 调用点变化: {call:#x}")
        struct.pack_into("<I", data, call - site.w0 - BASE, MOV_W0_M2)
        struct.pack_into("<I", data, call - BASE, isa.bl(call, site.stub))
    _add_library(data)
    return data


def build(src, site=IOS16):
    OUT = src.out
    OUT.mkdir(parents=True, exist_ok=True)
    library = OUT / "refract-mobileactivation.dylib"
    source = Path(__file__).with_name("activation_uik.m")
    subprocess.run(["xcrun", "--sdk", "iphoneos", "clang", "-arch", "arm64",
                    "-miphoneos-version-min=16.0", "-Os", "-fobjc-arc", "-dynamiclib",
                    "-framework", "Foundation", "-framework", "Security",
                    "-Wl,-not_for_dyld_shared_cache", "-Wl,-undefined,dynamic_lookup",
                    "-Wl,-no_fixup_chains", "-install_name", "/" + LIBRARY,
                    str(source), "-o", str(library)], check=True)
    daemon = OUT / "mobileactivationd"
    daemon.write_bytes(patch_data((src.os_root() / PATH).read_bytes(), site))
    hashes = [sign(library), sign(daemon)]
    (OUT / "activation.cdhashes").write_text("\n".join(hashes) + "\n")
    return hashes


def deploy(rd, mnt, src):
    OUT = src.out
    put(rd, OUT / "refract-mobileactivation.dylib", f"{mnt}/{LIBRARY}")
    put(rd, OUT / "mobileactivationd", f"{mnt}/{PATH}")


class Activation(Patch):
    id = "rootfs.activation"
    layer = "rootfs"
    role = "overlay"
    feature = "core"
    requires = ("rootfs.base_stream",)
    note = "激活 UIK 改用 SEA 引用密钥"

    def apply(self, ctx, art=None):
        src = source(ctx)
        ctx.patch_reports[self.id] = build(src)
        deploy(ctx.ssh, system(ctx), src)
