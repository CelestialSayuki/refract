"""AGX（A8X GPU）personality 补 gpu-core-count：系统信息"图形卡/显示器"的"核总数"读加速器节点的这个属性
（Apple Silicon 的 AGXAccelerator 有），iOS 驱动不发布，这一行就不显示。A8X 的 GPU（PowerVR GXA6850）是 8 核。
personality 里的键在驱动匹配后进它的注册表属性。
"""
from patches.lib.kernel.step import KernelStep

PERSONALITY = b"<key>IOKitPersonalities</key><dict><key>AGXG4G_A0</key><dict>"
CORES = 8


class AgxCoreCount(KernelStep):
    id = "kc.agx_core_count"
    feature = "macos"
    settings = {"kernel_mac_identity": True}
    switch = "kernel_mac_identity"
    note = "AGX personality 补 gpu-core-count（系统信息显示 GPU 核数）"

    def edit(self, ctx, ed):
        xml = ed.kernel.xml
        if xml.count(PERSONALITY) != 1:
            raise ValueError("AGXG4G_A0 personality 结构变化")
        at = xml.index(PERSONALITY) + len(PERSONALITY)
        xml = xml[:at] + f'<key>gpu-core-count</key><integer size="32">{CORES:#x}</integer>'.encode() + xml[at:]
        ed.set_prelink_info(xml)
