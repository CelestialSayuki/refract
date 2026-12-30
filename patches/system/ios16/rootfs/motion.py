"""20H392 的 locationd、CoreLocation、CoreMotion 识别 N56、N61 并启用原有 M8 能力。

locationd 通过 refract-closcar.dylib 创建 CLOscar，原有 SPU 分支保留。
CoreLocation、CoreMotion 的能力表在共享缓存里（cache_edits）。

三处都按 product-id 得到硬件枚举（N56 是 0x34，N61 是 0x35），再查 provider、caps 两张 int32 表。
两台都是 A8 + M8，指向同样的分支和能力桩；N61 改的是表里后一格（按 devices/ 里的 cl_platform 算）。
"""
import struct
from pathlib import Path

from core.iosbuild import build_macho, classic_fixups
from core.overlay import SourceItem, SourceOverlay
from patches.lib.model import device_model, hw
from patches.lib.userland import macho_patch

LOCATIOND = "usr/libexec/locationd"
LIBRARY = "usr/lib/refract-closcar.dylib"
FACTORY_SLOT = 0x101CEFDE8  # oscar_cl.c 的 FACTORY_SLOT
STUB = bytes.fromhex("80068052b7f6ff17")             # mov w0,#0x34; b 出口（各份出口偏移相同）
CAPS = 0x1457A03C01  # iOS 15 的 N56 能力位按 20H392 的布局换算


def _caps_stub(reg, branch):
    return struct.pack("<4I",
                       0xD2800000 | ((CAPS & 0xFFFF) << 5) | reg,
                       0xF2A00000 | (((CAPS >> 16) & 0xFFFF) << 5) | reg,
                       0xF2C00000 | ((CAPS >> 32) << 5) | reg,
                       branch)


# locationd __TEXT 文件偏移
_N56_CAPS = (
    (0x3ae3bc, bytes.fromhex("e0c1009000e00791"), STUB),
    (0x3ae3c4, bytes.fromhex("010080d2707d3f9428c600d0089147f9"), _caps_stub(19, 0x1400225B)),
    (0x3b64fc, bytes.fromhex("10000000"), bytes.fromhex("bc000000")),   # provider 表 [0x34]
    (0x3b6f10, bytes.fromhex("10000000"), bytes.fromhex("347affff")),   # caps 表 [0x34] → 桩
)
# 与机型无关：16 删掉的 CLOscar 由 refract-closcar.dylib 补回
OSCAR_EDITS = (
    # caps[0] → factory(false) → 保存 singleton。原有 caps[1] 的 SPU 分支在此之前。
    (0x8683a4, bytes.fromhex("1f0440f20005005468a00090080145f91f0500b101050054"),
     bytes.fromhex("2005003630a400f010f646f90000805200023fd622000014")),
    # CLGestureService 是 16 新增的（15 没有），只在 caps bit 2 时创建；计步通知器唯一的调用点（0xdf2904）不判空。
    # N56 照 15 不开手势：取值函数（只此一个调用方）改成直接 dispatch_once 并顺带置 w1=0，腾出调用点一格做 cbz。
    (0xb9afb0, bytes.fromhex("fd7bbfa9fd030091888a0090081543f91f0500b1a1000054e88900f000c546f9fd7bc1a8c0035fd6"),
     bytes.fromhex("fd7bbfa9fd030091808a009000a01891418000d021601991e7d41f94e88900f000c546f901008052fd7bc1a8c0035fd6")),
    (0xdf2904, bytes.fromhex("aba1f697620640f900107e1e01008052d7f1e197"),
     bytes.fromhex("aba1f697800000b4620640f900107e1ed7f1e197")),
)

LOCATIOND_EDITS = _N56_CAPS + OSCAR_EDITS
# 共享缓存地址
CORE_LOCATION_CAPS = 0x191D92EF8
CORE_MOTION_CAPS = 0x1919BD1D4
EDITS = (
    # CoreLocation（掩码寄存器 x20）
    (0x191d92ef0, bytes.fromhex("404e22d000602f91"), STUB),
    (CORE_LOCATION_CAPS, bytes.fromhex("010080d25333ae94a89e25b0083d46f9"), _caps_stub(20, 0x14017C24)),
    (0x191df1784, bytes.fromhex("10000000"), bytes.fromhex("bc000000")),
    (0x191df2218, bytes.fromhex("10000000"), bytes.fromhex("1013faff")),
    # CoreMotion（x19）
    (0x1919bd1cc, bytes.fromhex("406b22f000001f91"), STUB),
    (CORE_MOTION_CAPS, bytes.fromhex("010080d27c84bd9428bd25f0084944f9"), _caps_stub(19, 0x14001FB1)),
    (0x191ba6e30, bytes.fromhex("10000000"), bytes.fromhex("bc000000")),
    (0x191ba7304, bytes.fromhex("10000000"), bytes.fromhex("dc84ffff")),
)


# 分派表里按硬件枚举排的项（上面写的是 N56 那一格）
TABLES = {0x3b64fc, 0x3b6f10,                                        # locationd
          0x191df1784, 0x191df2218, 0x191ba6e30, 0x191ba7304}        # CoreLocation、CoreMotion


def for_model(edits, model):
    shift = (hw(model)["cl_platform"] - 0x34) * 4
    return tuple((at + shift if at in TABLES else at, old, new) for at, old, new in edits)


def patch_locationd(source, edits=LOCATIOND_EDITS, section=0xDC0, slot=FACTORY_SLOT):
    """section 是 __bss 的节头文件偏移，slot 是补出来给 factory 指针的地址（默认值是 16.7.16 的）。"""
    data = macho_patch.edit(source, edits, "locationd")
    # __DATA 的文件映射结束在 __bss 之前。扩展零填充区给 factory 指针。
    name, segment, addr, size, fileoff = struct.unpack_from("<16s16sQQI", data, section)
    if (name.rstrip(b"\0"), segment.rstrip(b"\0"), addr + size, fileoff) != (
            b"__bss", b"__DATA", slot, 0):
        raise ValueError("locationd __bss 布局不匹配")
    struct.pack_into("<Q", data, section + 40, size + 8)
    macho_patch.add_library(data, LIBRARY)
    return data


class Motion(SourceOverlay):
    id = "rootfs.motion"
    feature = "core"
    note = "locationd、CoreLocation、CoreMotion 认本机，补回 M8 的 CLOscar"
    defines = ()                # oscar_cl.c 的编译开关
    items = (SourceItem(source="patch:library", dest=LIBRARY, op="copy", depends_on_signing=True, mode=0o755, uid=0, gid=0),
             SourceItem(source="patch:locationd", dest=LOCATIOND, op="patch", depends_on_signing=True, mode=0o755, uid=0, gid=0))

    def locationd(self, ctx, original):
        return patch_locationd(original, for_model(LOCATIOND_EDITS, device_model(ctx)))

    def patch(self, ctx, name, item):
        output, version = Path(ctx.wk("motion")) / Path(item.dest).name, ctx.t["version"][3:]
        output.parent.mkdir(parents=True, exist_ok=True)
        if name == "library":
            build_macho(Path(__file__).with_name("oscar_cl.c"), output, f"{version}.0", "-Os", frameworks=("CoreFoundation", "IOKit"), dylib=f"/{LIBRARY}",
                        cflags=(f"-DLOCATIOND{version}", *(f"-D{x}" for x in self.defines), "-fblocks", "-lc++", *classic_fixups(), "-Wl,-no_warn_inits",
                                "-compatibility_version", "1.0", "-current_version", "1.0"))
        else:
            output.write_bytes(self.locationd(ctx, (Path(ctx.mount_userland()) / LOCATIOND).read_bytes()))
        macho_patch.sign(output, macho_patch.PRESERVE, *macho_patch.PAGE_4K, verify=True)
        return str(output)

    def cache_edits(self, ctx, cache):
        return for_model(EDITS, device_model(ctx))
