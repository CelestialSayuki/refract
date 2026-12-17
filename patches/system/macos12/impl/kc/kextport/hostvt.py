"""宿主 iOS kext 里的类：iOS 与 macOS 各自编译，方法集合可能不同（IOStorageFamily 的头文件按 TARGET_OS_OSX
增删方法、改签名：IOMedia macOS 去填充 193 槽、iOS 191），"去填充即 iOS 槽"不成立。

ios_storage_vtables.json：用 iOS 条件宏编存储头文件的 arm64e 探针，各类 iOS vtable 每槽的判别值（槽数与
iOS 内核里实际 vtable 逐类一致）。macOS 槽按判别值找 iOS 槽；找不到 = iOS 没有这个方法（调用处换 brk）。
宿主 kext 里从这些类派生的子类（APFS、EncryptedBlockStorage 等）：自己新增的槽顺序接在 iOS 父类之后，
用 iOS 内核里该类 vtable 的实际长度核对，对不上就标"未知"（用到即报错，不猜）。
结果作 DiscMap 的覆盖：（macOS 槽偏移, 判别值）→ iOS 槽偏移 | None（iOS 没有）| "unknown"。"""
import json
import re
from pathlib import Path

from patches.system.macos12.impl.kc.kextport import abi

TABLE = Path(__file__).with_name("ios_storage_vtables.json")


def _mac_parent(fs, cls):
    s = fs.syms.get(f"__ZN{len(cls)}{cls}10superClassE")
    f = fs.fixups.get(s[0]) if s else None
    n = fs.sym_at(f.target) if f else None
    m = re.match(r"__ZN(\d+)(\w+)10gMetaClassE$", n or "")
    return m.group(2)[:int(m.group(1))] if m else None


def _mac_unpad(fs, cls):
    z = fs.syms.get(f"__ZTV{len(cls)}{cls}")
    return abi.unpad(fs, abi.mac_vtable(fs, z[0] + 16)) if z else []


def overrides(fs, host, iosmaps):
    """iosmaps：{bundle: IOSMap}（取 iOS 内核里实际 vtable 长度做核对）。→ (覆盖表, 报告)。"""
    probed = json.loads(TABLE.read_text())["classes"]
    out, report = {}, {}

    def put(key, val):
        if key in out and out[key] != val:
            out[key] = "unknown"
        else:
            out[key] = val
    for cls, divs in probed.items():
        idx = {}
        for k, d in enumerate(divs):
            idx.setdefault(d, []).append(k)
        absent = []
        for old, f in _mac_unpad(fs, cls):
            ks = idx.get(f.div, [])
            if len(ks) == 1:
                put((old * 8, f.div), ks[0] * 8)
            else:
                put((old * 8, f.div), None if not ks else "unknown")
                absent.append(fs.sym_at(f.target))
        report[cls] = dict(ios=len(divs), mac=len(_mac_unpad(fs, cls)), absent=absent)
    ios_len = {}
    for m in iosmaps.values():
        if m is None:
            continue
        for cls, c in m.classes.items():
            if c.get("vt"):
                ios_len[cls] = len(abi.ios_vtable(host, c["vt"]))
    for cls in ios_len:
        if cls in probed:
            continue
        chain, p = [], _mac_parent(fs, cls)
        while p and p not in probed:
            chain.append(p)
            p = _mac_parent(fs, p)
        if not p:
            continue
        mu, mp = _mac_unpad(fs, cls), _mac_unpad(fs, p)
        base = len(probed[p])
        own = mu[len(mp):]
        ok = ios_len[cls] == base + len(own)
        for j, (old, f) in enumerate(own):
            put((old * 8, f.div), (base + j) * 8 if ok else "unknown")
        report[cls] = dict(parent=p, ios=ios_len[cls], expect=base + len(own), ok=ok)
    return out, report
