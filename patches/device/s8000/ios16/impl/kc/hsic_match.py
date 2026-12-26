"""J71s 的 HSIC 驱动按节点名匹配，N66 同名节点实际连接 PCIe。"""
from copy import deepcopy

from patches.device.s8000.impl.dt.dt_patch import properties
from patches.lib.kernel import Kernel

NAME = "AppleBasebandN61"
BUNDLE = "com.apple.driver." + NAME
READY = "function-hsic_ready"
KEY = "IOPropertyExistsMatch"


def expected(kernel):
    info = deepcopy(kernel.kexts[BUNDLE])
    item = info["IOKitPersonalities"][NAME]
    if (item["IOClass"] != NAME or item["IOProviderClass"] != "IOPlatformDevice"
            or item["IONameMatch"] != "baseband" or KEY in item):
        raise ValueError("J71s HSIC 基带匹配项与 20H392 不符")
    item[KEY] = READY
    return info


def verify(original, final, tree):
    node = properties(tree, "baseband")
    if READY in node or "function-pcie_port_control" not in node:
        raise ValueError("N66 基带连接应为 PCIe")
    if final.kexts[BUNDLE] != expected(original):
        raise ValueError("HSIC 基带匹配条件读回不符")


def apply(ctx, art, patch_id):
    kernel = Kernel(art)
    wanted = expected(kernel)
    # 在 J71s 原有字典中插入一个属性。保留驱动本身和所有预链接引用。
    anchor = f"<key>{NAME}</key><dict><key>IOClass</key><string>{NAME}</string>".encode()
    if kernel.xml.count(anchor) != 1:
        raise ValueError("无法唯一定位 J71s HSIC 基带驱动")
    entry = f"<key>{KEY}</key><string>{READY}</string>".encode()
    xml = kernel.xml.replace(anchor, anchor + entry)
    seg = next(s for s in kernel.segs if s["name"] == "__PRELINK_INFO")
    if len(xml) >= seg["fs"]:
        raise ValueError("HSIC 匹配项超出预链接信息段")
    data = bytearray(kernel.data)
    data[seg["fo"]:seg["fo"] + seg["fs"]] = xml.ljust(seg["fs"], b"\0")
    out = ctx.driver_work / "hsic.raw"
    out.write_bytes(data)
    info = dict(kernel.info)
    info["_PrelinkInfoDictionary"] = [
        wanted if item is kernel.kexts[BUNDLE] else item for item in info["_PrelinkInfoDictionary"]
    ]
    if Kernel(out).info != info:
        raise ValueError("HSIC 匹配项以外的预链接信息发生变化")
    ctx.patch_reports[patch_id] = {"driver": NAME, KEY: READY}
    return out
