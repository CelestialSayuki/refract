"""已加载 kext 的集合种类报 Primary（kernelmanagerd 按 bundle id 查路径，磁盘图标要用）。"""
import struct

from patches.lib.kernel.step import KernelStep
from patches.system.macos12.kc import _sites


class KextCollectionType(KernelStep):
    id = "kc.kext_collection_type"
    feature = "macos"
    settings = {"kernel_mac_identity": True}
    switch = "kernel_mac_identity"
    note = "已加载 kext 的集合种类报 Primary（kernelmanagerd 按 bundle id 查路径，磁盘图标要用）"

    def edit(self, ctx, ed):
        cfg = _sites.load(ctx, "KEXT_COLLECTION_TYPE")
        names, old, new = cfg["names"], cfg["old"], cfg["new"]
        kernel, data = ed.kernel, ed.data
        if kernel.read(old, 3) != b"??\0" or kernel.read(new, 8) != b"Primary\0":
            raise ValueError("kext 集合种类名表字符串变化")
        off = kernel.offset(names + 8, 8)                       # 表按 kc_type + 1 索引，改 kc_type 0 那项
        if struct.unpack_from("<Q", data, off)[0] != old:
            raise ValueError("kext 集合种类名表项变化")
        struct.pack_into("<Q", data, off, new)
