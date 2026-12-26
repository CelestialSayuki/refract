"""AGX（A8X GPU）personality 补 gpu-core-count：系统信息"图形卡/显示器"的"核总数"读加速器节点的这个属性
（Apple Silicon 的 AGXAccelerator 有），iOS 驱动不发布，这一行就不显示。A8X 的 GPU（PowerVR GXA6850）是 8 核。
personality 里的键在驱动匹配后进它的注册表属性。
"""
from core.patch import Patch
from patches.lib.kernel.image import Kernel

PERSONALITY = b"<key>IOKitPersonalities</key><dict><key>AGXG4G_A0</key><dict>"
CORES = 8


class AgxCoreCount(Patch):
    id = "kc.agx_core_count"
    layer = "kc"
    feature = "macos"
    settings = {"kernel_mac_identity": True}
    switch = "kernel_mac_identity"
    requires = ("kc.j81_clean",)
    note = "AGX personality 补 gpu-core-count（系统信息显示 GPU 核数）"

    def apply(self, ctx, art):
        kernel = Kernel(art)
        xml = kernel.xml
        if xml.count(PERSONALITY) != 1:
            raise ValueError("AGXG4G_A0 personality 结构变化")
        at = xml.index(PERSONALITY) + len(PERSONALITY)
        xml = xml[:at] + f'<key>gpu-core-count</key><integer size="32">{CORES:#x}</integer>'.encode() + xml[at:]
        seg = next(s for s in kernel.segs if s["name"] == "__PRELINK_INFO")
        if len(xml) > seg["fs"]:
            raise ValueError("prelink plist 超出段")
        data = bytearray(kernel.data)
        data[seg["fo"]:seg["fo"] + seg["fs"]] = xml.ljust(seg["fs"], b"\0")
        out = ctx.wk("kc.agx-core-count.raw")
        with open(out, "wb") as f:
            f.write(data)
        return out
