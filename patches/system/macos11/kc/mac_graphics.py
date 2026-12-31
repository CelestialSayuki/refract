"""macOS 11 图形框架配 iOS 14 内核：IOSurface 创建、IOMFB swap 记录、内屏模式表、IOAccelerator 编号翻译。"""
import struct
from pathlib import Path

from core.patch import Patch
from patches.lib.epitaxy import isa
from patches.lib.kernel import kcc
from patches.lib.kernel.cave import allocate_prelink
from patches.lib.kernel.image import Kernel
from patches.system.macos12.kc.adbe_digital_modes import elements
from patches.system.macos12.kc import _sites

HERE = Path(__file__).parent
SOURCES = (HERE / "mac_graphics.c", HERE / "mac_graphics.S")
REGION = 0xfffffff000000000
COLOR_ID, TIMING_ID = 1, 1                      # 表里唯一的内屏模式；C 端按它认 setDigitalOutMode
ANY = 0xffffffff                                 # kIOUCVariableStructureSize：不核对个数


class MacGraphics(Patch):
    id = "kc.mac_graphics"
    layer = "kc"
    feature = "macos"
    after = ("kc.kextport", "kc.iosurface", "kc.audit_sessions")
    note = "macOS 11 图形框架 → iOS 14 内核：IOSurface、swap 记录、内屏模式、GPU 编号"

    def apply(self, ctx, art):
        kernel = Kernel(art)
        sites = _sites.load(ctx, "GRAPHICS")
        for name, (at, words) in sites["hooks"].items():
            if struct.unpack(f"<{len(words)}I", kernel.read(at, 4 * len(words))) != words:
                raise ValueError(f"{name}：{at:#x} 与地址表不符")
        for name, (at, want) in sites["slots"].items():
            if struct.unpack("<Q", kernel.read(at, 8))[0] != want:
                raise ValueError(f"{name}：{at:#x} 指向的不是 {want:#x}")
        create = sites["hooks"]["surf_create"][0]
        entry = kernel.offset(sites["surf_create_entry"], 24)
        data = bytearray(kernel.data)
        if struct.unpack_from("<QIIII", data, entry) != (create, 1, ANY, 0, 0xf60):
            raise ValueError("IOSurface 创建的方法表项与预期不符")

        symbols = {k.lstrip("_"): v for k, v in kernel.symbols().items()}
        symbols |= {f"back_{n}": at + 4 for n, (at, _) in sites["hooks"].items()} | {"base_shared": sites["base_shared"]}
        defines = {f"WORD_{n}": hex(w[0]) for n, (_, w) in sites["hooks"].items()}
        defines |= {"COLOR_ID": COLOR_ID, "TIMING_ID": TIMING_ID}
        objs = kcc.compile_sources(SOURCES, ctx.wk("mac_graphics"), defines)
        code, data_size, _ = kcc.link(objs, REGION, REGION + 0x100000, symbols | {k: REGION for k in symbols if k.startswith(("back_", "base_"))})
        if data_size:
            raise ValueError("mac_graphics 不应有可写数据")
        base = allocate_prelink(kernel, len(code))
        code, _, labels = kcc.link(objs, base, base + 0x100000, symbols)
        at = kernel.offset(base, len(code))
        data[at:at + len(code)] = code
        for name, (site, _) in sites["hooks"].items():
            struct.pack_into("<I", data, kernel.offset(site, 4), isa.b(site, labels[f"refract_{name}"]))
        struct.pack_into("<I", data, entry + 8, ANY)

        xml, head = kernel.xml, sites["display_personality"]
        if xml.count(head) != 1:
            raise ValueError("显示驱动的 personality 结构变化")
        xml = xml.replace(head, head + elements(COLOR_ID, TIMING_ID))
        info = next(s for s in kernel.segs if s["name"] == "__PRELINK_INFO")
        if len(xml) > info["fs"]:
            raise ValueError("prelink plist 超出段")
        data[info["fo"]:info["fo"] + info["fs"]] = xml.ljust(info["fs"], b"\0")
        out = Path(ctx.wk("mac_graphics")) / "kc.mac_graphics.raw"
        out.write_bytes(data)
        return str(out)
