"""16.7.16 backboardd 忽略没有 Placement 的接近传感器服务，不再把 NSNull 当包装器用。

N56 的接近传感器集成在触摸控制器里：mtmergeprops 加载 N56.mtprops 固件后，MultitouchHID 给
AppleMultitouchN1SPI 服务加上 (0xff00, 8) 的 usage pair。16 的 backboardd 只认独立接近传感器：
-[BKHIDUISensorServiceMatchingWrapper matcher:servicesDidMatch:] 用 bs_map: 把服务映射成包装器，
接近传感器的工厂块在 Placement != 1 时记 "ignoring discrete prox service ... not top placement" 并返回 nil，
bs_map: 把 nil 存成 NSNull，随后 _applyUIMode:toWrappers: 发 applyUIMode: 给 NSNull，backboardd abort，
SpringBoard 跟着反复重启（第 28 轮，-[NSNull applyUIMode:]）。

改法：0x1000607ec 的 bl bs_map: 换成同签名的 bl bs_compactMap:（backboardd 自带 stub），nil 直接丢弃。

"""
import struct

from patches.ios16.impl.rootfs.common import OUT, os_root, put, sign

SITE = 0x607EC                 # 0x1000607ec，文件偏移 = 虚拟地址 - 0x100000000
BS_MAP = 0x96120               # stub: bs_map:
BS_COMPACT_MAP = 0x96080       # stub: bs_compactMap:


def _bl(pc, target):
    return 0x94000000 | (((target - pc) >> 2) & 0x3ffffff)


def patch_data(source):
    data = bytearray(source)
    if struct.unpack_from("<I", data, SITE)[0] != _bl(SITE, BS_MAP):
        raise ValueError("backboardd bs_map: 调用点变化")
    struct.pack_into("<I", data, SITE, _bl(SITE, BS_COMPACT_MAP))
    return data


def build():
    OUT.mkdir(parents=True, exist_ok=True)
    path = OUT / "backboardd"
    path.write_bytes(patch_data((os_root() / "usr/libexec/backboardd").read_bytes()))
    cdhash = sign(path)
    (OUT / "backboardd.cdhashes").write_text(cdhash + "\n")
    return cdhash


def deploy(rd, mnt):
    put(rd, OUT / "backboardd", f"{mnt}/usr/libexec/backboardd")
