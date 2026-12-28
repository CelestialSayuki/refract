"""激活用的 UIK 改用 SEA 引用密钥：15 起 mobileactivationd 让 SEP 维护系统 UIK，原机 12 的 SEP 固件不支持（AppleKeyStore selector 43 失败）。

- bump / commit 走静态链入的 aks_system_key_operation(2, op)：每处调用把 mov w0,#2 改成 #-2，bl 改到 SecKeyCopySystemKey 的存根，op 仍在 x1。
- 加载 /usr/lib/refract-mobileactivation.dylib（<系统>.m），接管 SecKeyCopySystemKey：type 2 / 3（已提交、待提交的 UIK）和 -2 用
  系统容器 Library/uik 里存的引用密钥，生成参数同 14；其余类型照旧。
- 15 另有自己的 copy_uik，入口也接到 SecKeyCopySystemKey 的存根，w0 的 0x40000000 位标出是它调的。
- 16 自带的 legacy UIK 路径只认 Library/uik/uik.pem，不建这个文件就不会触发。type 9（DAK）不管，失败只记日志。
"""
import hashlib
from pathlib import Path
import struct
import subprocess
from typing import NamedTuple

from core.overlay import SourceItem, SourceOverlay
from patches.lib.epitaxy import isa
from patches.lib.userland import macho_patch

DAEMON = "usr/libexec/mobileactivationd"
LIBRARY = "usr/lib/refract-mobileactivation.dylib"
BASE = 0x100000000


class Site(NamedTuple):
    """一个系统版本的 mobileactivationd：原件、两个函数、UIK 调用点。"""
    sha256: str
    operation: int          # aks_system_key_operation
    stub: int               # SecKeyCopySystemKey 的存根
    calls: tuple            # bl aks_system_key_operation
    w0: int = 16            # mov w0,#2 在 bl 前多少字节；mov w1 紧跟其后
    copy_uik: tuple = ()    # copy_uik 的 (文件偏移, 原来开头 8 字节)


SITES = {
    "ios15": Site("75279a18fcfb2b7382f96c4c6e56321e58ffbccaa3d034cb16855e5076c86229", 0x100083c34, 0x1001cf158,
                  (0x10003b620, 0x100022284, 0x10002813c, 0x100028150), copy_uik=(0x32884, "ff4303d1fc6f07a9")),
    "ios16": Site("bacffe352e6768c47615ccf5a6823ba0d48984ead504e59dbce48cb4733e4a58", 0x1000908bc, 0x1001bfa84,
                  (0x100042f80, 0x1000070ac, 0x100021124, 0x100021164, 0x10002c948)),
}


def patch_data(source, site):
    if hashlib.sha256(source).hexdigest() != site.sha256:
        raise ValueError("mobileactivationd 不是这个版本的原件")
    data = bytearray(source)
    for call in site.calls:
        argument = call - site.w0 - BASE
        if (struct.unpack_from("<I", data, argument + 4)[0] & ~(3 << 5)) != 0x52800001:         # mov w1, #1/#2
            raise ValueError(f"UIK 调用点变化: {call:#x}")
        macho_patch.edit(data, ((argument, 0x52800040, 0x12800020),                              # mov w0, #2 → #-2
                                (call - BASE, isa.bl(call, site.operation), isa.bl(call, site.stub))), "mobileactivationd")
    if site.copy_uik:
        offset, before = site.copy_uik
        code = struct.pack("<2I", 0x32020000, isa.b(BASE + offset + 4, site.stub))              # orr w0, w0, #0x40000000; b 存根
        macho_patch.edit(data, ((offset, before, code),), "mobileactivationd")
    macho_patch.add_library(data, LIBRARY)
    return data


class Activation(SourceOverlay):
    id = "rootfs.activation"
    versions = tuple(SITES)
    feature = "core"
    note = "激活的 UIK 改用 SEA 引用密钥"
    items = (SourceItem(source="patch:daemon", dest=DAEMON, op="copy", depends_on_signing=True, mode=0o755, uid=0, gid=0),
             SourceItem(source="patch:library", dest=LIBRARY, op="copy", depends_on_signing=True, mode=0o755, uid=0, gid=0))

    def patch(self, ctx, name, item):
        version, output = ctx.t["version"], Path(ctx.wk("activation")) / Path(item.dest).name
        output.parent.mkdir(parents=True, exist_ok=True)
        if name == "library":
            subprocess.run(["xcrun", "--sdk", "iphoneos", "clang", "-arch", "arm64", f"-miphoneos-version-min={version[3:]}.0",
                            "-Os", "-fobjc-arc", "-dynamiclib", "-framework", "Foundation", "-framework", "Security",
                            "-Wl,-not_for_dyld_shared_cache", "-Wl,-undefined,dynamic_lookup", "-Wl,-no_fixup_chains",
                            "-install_name", "/" + LIBRARY, str(Path(__file__).with_name(version + ".m")), "-o", str(output)],
                           check=True, capture_output=True)
        else:
            output.write_bytes(patch_data((Path(ctx.mount_userland()) / DAEMON).read_bytes(), SITES[version]))
        macho_patch.sign(output, macho_patch.PRESERVE, *macho_patch.PAGE_4K, verify=True)
        return str(output)
