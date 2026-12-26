"""已加载 kext 的集合种类报 Primary（启动集合），kernelmanagerd 才认得、能按 bundle id 答出路径。

OSKext::copyInfo 的 _BundleCollectionType 按 kc_type 查名字表（-1 Codeless、0 "??"、1 Primary、2 System、3 Auxiliary）。
fileset 内核里启动 KC 的 kext 是 1；iOS kernelcache 不是 fileset，prelinked kext 的 kc_type 全是 0，报 "??"。
kernelmanagerd / kmutil 只认 Primary/System/Auxiliary/Codeless，"??" 的条目被丢掉：kmutil showloaded 列表为空，
KextManagerCreateURLForBundleIdentifier 查 com.apple.iokit.IOStorageFamily 报 not found，磁盘没有图标
（OSBundlePath 本身是对的：/System/Library/Extensions/IOStorageFamily.kext）。iOS kernelcache 就是启动集合，
名字表里 0 那项改指 "Primary"；只改报给用户态的名字，kc_type 本身不动。
"""
import struct

from core.patch import Patch
from patches.lib.kernel.image import Kernel

NAMES = 0xfffffff0070f6ed0                 # 集合种类名表，按 kc_type + 1 索引
ENTRY = NAMES + 8                          # kc_type 0
OLD, NEW = 0xfffffff00708b6d0, 0xfffffff00708a769     # "??" → "Primary"


class KextCollectionType(Patch):
    id = "kc.kext_collection_type"
    layer = "kc"
    feature = "macos"
    settings = {"kernel_mac_identity": True}
    switch = "kernel_mac_identity"
    requires = ("kc.j81_clean",)
    note = "已加载 kext 的集合种类报 Primary（kernelmanagerd 按 bundle id 查路径，磁盘图标要用）"

    def apply(self, ctx, art):
        kernel = Kernel(art)
        data = bytearray(kernel.data)
        off = kernel.offset(ENTRY, 8)
        if struct.unpack_from("<Q", data, off)[0] != OLD or kernel.read(NEW, 8) != b"Primary\0":
            raise ValueError("OSKext 集合种类名表变化")
        struct.pack_into("<Q", data, off, NEW)
        out = ctx.wk("kc.kext-collection-type.raw")
        with open(out, "wb") as f:
            f.write(data)
        return out
