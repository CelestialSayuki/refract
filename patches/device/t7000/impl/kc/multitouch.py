"""iPad mini 4 的触摸驱动换用原机的参数。"""
from collections import Counter
from copy import deepcopy
import plistlib
import re

from patches.lib.kernel.kext_layout import compact_plist


def intern_strings(xml):
    """重复的长字符串改成引用，腾出空间。"""
    counts = Counter(re.findall(rb'<string>([^<]*)</string>', xml))
    next_id = max(map(int, re.findall(rb' ID="([0-9]+)"', xml)), default=-1) + 1
    shared = {}

    def replace(match):
        nonlocal next_id
        value = match[1]
        if len(value) < 12 or counts[value] < 3:
            return match[0]
        if value in shared:
            return b'<string IDREF="' + shared[value] + b'"/>'
        identifier = str(next_id).encode()
        next_id += 1
        shared[value] = identifier
        return b'<string ID="' + identifier + b'">' + value + b'</string>'

    return re.sub(rb'<string>([^<]*)</string>', replace, xml)


def touch(native, target, model):
    """返回新内核字节。native 是原机 12.5.8 内核。"""
    source = next(iter(native.kexts["com.apple.driver.AppleMultitouchSPI" + model]["IOKitPersonalities"].values()))
    info = deepcopy(target.info)
    entry = next(e for e in info["_PrelinkInfoDictionary"]
                 if e["CFBundleIdentifier"] == "com.apple.driver.AppleMultitouchSPIJ96")
    personality = entry["IOKitPersonalities"]["AppleMultitouchSPI - J96"]
    for name in ("IONameMatch", "fll-mval", "mt-merge-personality", "ref-clk-div-val", "touch-size-id"):
        personality[name] = deepcopy(source[name])
    personality.pop("parser-options", None)
    xml = intern_strings(compact_plist(plistlib.dumps(info, sort_keys=False)))
    segment = next(s for s in target.segs if s["name"] == "__PRELINK_INFO")
    if len(xml) > segment["fs"]:
        raise ValueError("触摸参数放不进 __PRELINK_INFO")
    data = bytearray(target.data)
    data[segment["fo"]:segment["fo"] + segment["fs"]] = xml.ljust(segment["fs"], b"\0")
    return data
