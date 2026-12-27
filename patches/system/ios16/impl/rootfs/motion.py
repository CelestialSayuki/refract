"""20H392 的 locationd、CoreLocation、CoreMotion 识别 N56 并启用原有 M8 能力。

locationd 通过 refract-closcar.dylib 创建 CLOscar，原有 SPU 分支保留。
CoreLocation、CoreMotion 的能力表由 dsc_resign / dsc_deploy 更新。
"""
import struct
import subprocess
from pathlib import Path

from core.patch import Patch
from patches.shared.impl.model import all_models, hw
from patches.system.ios16.impl.rootfs.common import put, sign, source, system
from patches.system.ios16.impl.rootfs.activation import _add_library
from patches.lib.userland import macho_patch

LOCATIOND = "usr/libexec/locationd"
LIBRARY = "usr/lib/refract-closcar.dylib"
FACTORY_SLOT = 0x101CEFDE8  # oscar_cl.c 的 FACTORY_SLOT
STUB = bytes.fromhex("80068052b7f6ff17")             # mov w0,#0x34; b 出口（各份出口偏移相同）
CAPS = 0x1457A03C01  # iOS 15 的 N56 能力位按 20H392 的布局换算
PREVIOUS_CAPS = 0x10A03C01


def _caps_stub(reg, branch, caps=CAPS):
    return struct.pack("<4I",
                       0xD2800000 | ((caps & 0xFFFF) << 5) | reg,
                       0xF2A00000 | (((caps >> 16) & 0xFFFF) << 5) | reg,
                       0xF2C00000 | ((caps >> 32) << 5) | reg,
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
# dyld cache VA
CORE_LOCATION_CAPS = 0x191D92EF8
CORE_MOTION_CAPS = 0x1919BD1D4
LEGACY_STUBS = {
    CORE_LOCATION_CAPS: _caps_stub(20, 0x14017C24, PREVIOUS_CAPS),
    CORE_MOTION_CAPS: _caps_stub(19, 0x14001FB1, PREVIOUS_CAPS),
}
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


# N61：CoreLocation/CoreMotion 的派发按硬件类型全局值分支，N61 上读出来不是 N56 的 0x34，
# 四条加载指令直接改成 N56 的常量（20H392 的 .05 缓存；N61 实测转屏、指南针、相机方向正常）
N61_EDITS = (
    (0x1919bd7a0, bytes.fromhex("14114db9"), bytes.fromhex("94068052")),   # ldr w20,[x8,#0xd10] → mov w20,#0x34
    (0x1919c4ce4, bytes.fromhex("14114db9"), bytes.fromhex("94068052")),   # ldr w20,[x8,#0xd10] → mov w20,#0x34
    (0x191d8dbb0, bytes.fromhex("145944b9"), bytes.fromhex("94068052")),   # ldr w20,[x8,#0x458] → mov w20,#0x34
    (0x191df1bd4, bytes.fromhex("155944b9"), bytes.fromhex("b5068052")),   # ldr w21,[x8,#0x458] → mov w21,#0x35
)


def _file_edits(data, edits):
    off, count = struct.unpack_from("<II", data, 0x10)
    maps = [struct.unpack_from("<QQQ", data, off + 32 * i) for i in range(count)]
    out = []
    for va, old, new in edits:
        for address, size, fileoff in maps:
            if address <= va and va + len(old) <= address + size:
                out.append((fileoff + va - address, old, new))
    return out


# 机型值已确定的机型（见 device/<型号>/model.py 的 MOTION_16_READY）。
# 未就绪的机型会被跳过（见 dsc_resign / dsc_deploy），不会套用 N56 的值。
READY_MODELS = tuple(m for m in all_models() if hw(m).MOTION_16_READY)


def _model_values_ready(model):
    """只放行 READY_MODELS：N56，以及 MOTION_16_READY 打开后的 N61。"""
    if model not in READY_MODELS:
        raise NotImplementedError(
            f"motion: {model} 的机型值尚未确定（现只有 {READY_MODELS}），拒绝打半套补丁")


def file_edits(data, model="N56"):
    _model_values_ready(model)
    edits = EDITS + (N61_EDITS if model == "N61" else ())
    return _file_edits(data, edits)


def legacy_bytes(data):
    edits = ((va, old, LEGACY_STUBS[va]) for va, old, _ in EDITS if va in LEGACY_STUBS)
    return {pos: old_stub for pos, _, old_stub in _file_edits(data, edits)}


def apply(data, model="N56"):
    """在 bytearray 上打补丁（已打过的跳过），返回打了的条数。"""
    _model_values_ready(model)
    done = 0
    legacy = legacy_bytes(data)
    for pos, old, new in file_edits(data, model):
        cur = bytes(data[pos:pos + len(old)])
        if cur == new:
            continue
        if cur not in (old, legacy.get(pos)):
            raise ValueError(f"dyld cache {pos:#x}: 内容不是预期的原指令")
        data[pos:pos + len(new)] = new
        done += 1
    return done


def patch_locationd(source, edits=LOCATIOND_EDITS, section=0xDC0, slot=FACTORY_SLOT):
    """section 是 __bss 的节头文件偏移，slot 是补出来给 factory 指针的地址（默认值是 16.7.16 的）。"""
    data = macho_patch.edit(source, edits, "locationd")
    # __DATA 的文件映射结束在 __bss 之前。扩展零填充区给 factory 指针。
    name, segment, addr, size, fileoff = struct.unpack_from("<16s16sQQI", data, section)
    if (name.rstrip(b"\0"), segment.rstrip(b"\0"), addr + size, fileoff) != (
            b"__bss", b"__DATA", slot, 0):
        raise ValueError("locationd __bss 布局不匹配")
    struct.pack_into("<Q", data, section + 40, size + 8)
    _add_library(data, LIBRARY)
    return data


def build(src, edits=LOCATIOND_EDITS):
    out = src.out
    out.mkdir(parents=True, exist_ok=True)
    path = out / "locationd"
    library = out / Path(LIBRARY).name
    source = Path(__file__).with_name("oscar_cl.c")
    subprocess.run(["xcrun", "--sdk", "iphoneos", "clang", "-arch", "arm64",
                    "-miphoneos-version-min=16.0", "-Os", "-fblocks", "-dynamiclib",
                    "-framework", "CoreFoundation", "-framework", "IOKit", "-lc++",
                    "-Wl,-no_fixup_chains", "-Wl,-no_warn_inits", "-install_name", f"/{LIBRARY}",
                    "-compatibility_version", "1.0", "-current_version", "1.0",
                    str(source), "-o", str(library)], check=True)
    path.write_bytes(patch_locationd((src.os_root() / LOCATIOND).read_bytes(), edits))
    cdhashes = [sign(library), sign(path)]
    (out / "motion.cdhashes").write_text("\n".join(cdhashes) + "\n")
    return cdhashes


def deploy(rd, mnt, src):
    for relative in (LIBRARY, LOCATIOND):
        put(rd, src.out / Path(relative).name, f"{mnt}/{relative}")


class Motion(Patch):
    id = "rootfs.motion"
    layer = "rootfs"
    role = "overlay"
    feature = "core"
    requires = ("rootfs.base_stream",)
    note = "locationd + CLOscar"

    def apply(self, ctx, art=None):
        src = source(ctx)
        ctx.patch_reports[self.id] = build(src)
        deploy(ctx.ssh, system(ctx), src)
