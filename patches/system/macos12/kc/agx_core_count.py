"""AGX（GPU）personality 补 gpu-core-count：系统信息"图形卡/显示器"的"核总数"读加速器节点的这个属性
（Apple Silicon 的 AGXAccelerator 有），iOS 驱动不发布，这一行就不显示。核数和 personality 名写在 devices/ 的 gpu 里。
personality 里的键在驱动匹配后进它的注册表属性。
"""
from patches.lib.kernel.step import KernelStep
from patches.lib.model import hw

PERSONALITY = "<key>IOKitPersonalities</key><dict><key>{}</key><dict>"


class AgxCoreCount(KernelStep):
    id = "kc.agx_core_count"
    feature = "macos"
    settings = {"kernel_mac_identity": True}
    switch = "kernel_mac_identity"
    note = "AGX personality 补 gpu-core-count（系统信息显示 GPU 核数）"

    def edit(self, ctx, ed):
        xml, gpu = ed.kernel.xml, hw(ctx)["gpu"]
        head = PERSONALITY.format(gpu["personality"]).encode()
        if xml.count(head) != 1:
            raise ValueError(f"{gpu['personality']} personality 结构变化")
        at = xml.index(head) + len(head)
        xml = xml[:at] + f'<key>gpu-core-count</key><integer size="32">{gpu['cores']:#x}</integer>'.encode() + xml[at:]
        ed.set_prelink_info(xml)
