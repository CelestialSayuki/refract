"""软件 SecureToken 的内核侧（逻辑见 securetoken.c，跳板见 securetoken.S）。

- apfs：AppleAPFSUserClient 分发表（__PLK_DATA_CONST，每项 24 字节）的空项填上新函数，
  新函数指针登记进 _PrelinkLinkKASLROffsets。
- AppleKeyStore：AppleKeyStoreUserClient::externalMethod 首条 `sub sp, sp, #0x190` 换成跳到 _hk_aks。
- 单卷目标（volumes.single_volume=True）通过 -DSTORE_PATH 存到 /private/var/db/refract-unlockrecords。
"""
import struct
from pathlib import Path

from core.patch import Patch
from patches.lib.epitaxy import isa
from patches.lib.epitaxy.emit import add_slots
from patches.lib.kernel import kcc
from patches.lib.kernel.cave import allocate_prelink
from patches.lib.kernel.image import Kernel
from patches.system.macos12.kc.xnu.build import data_slack
from patches.system.macos12.kc import _sites

HERE = Path(__file__).parent
NOP = 0xd503201f
VARIABLE = 0xffffffff                                          # kIOUCVariableStructureSize
# selector: (函数, structIn 尺寸, structOut 尺寸)，尺寸照 macOS apfs.kext
APFS = {
    0x0d: ("refract_apfs_record_get", 0x18, VARIABLE),
    0x0e: ("refract_apfs_record_list", 8, VARIABLE),
    0x10: ("refract_apfs_record_add", 0x48, 0),
    0x11: ("refract_apfs_record_remove", 0x18, 0),
    0x12: ("refract_apfs_crypto_progress", 8, VARIABLE),
    0x13: ("refract_apfs_vek_state", 4, 2),
    0x14: ("refract_apfs_user_protection", 0x30, 0),
    0x16: ("refract_apfs_bind_kek", 0x40, 0),
    0x37: ("refract_apfs_record_count", 4, 8),
}
KPI = ("copyin", "IOMallocData", "IOFreeData", "IOLockAlloc", "IOLockLock", "IOLockUnlock", "vnode_open",
       "vnode_close", "vn_rdwr", "vfs_context_kernel", "vfs_context_ucred", "vfs_context_proc", "kauth_getuid",
       "read_random", "SHA256_Init", "SHA256_Update", "SHA256_Final", "memcpy", "memset", "memcmp", "printf")


def build(ctx, art):
    cfg = _sites.load(ctx, "SECURETOKEN")
    aks_site, aks_word = cfg["aks_site"], cfg["aks_word"]
    apfs_table, apfs_max = cfg["apfs_table"], cfg["apfs_max"]

    kernel = Kernel(art)
    word = lambda va: struct.unpack_from("<I", kernel.data, kernel.offset(va, 4))[0]
    if word(aks_site) != aks_word:
        raise ValueError("AppleKeyStoreUserClient::externalMethod 入口变化")
    for sel in APFS:
        if sel > apfs_max or any(struct.unpack_from("<QQQ", kernel.data, kernel.offset(apfs_table + 24 * sel, 24))):
            raise ValueError(f"APFS user client selector {sel:#x} 不再是空项")

    symbols = {k.lstrip("_"): v for k, v in kernel.symbols().items()}
    missing = [n for n in KPI if n not in symbols]
    if missing:
        raise ValueError(f"内核缺符号: {', '.join(missing)}")

    defines = {}
    if ctx.t.get("volumes", {}).get("single_volume"):
        defines["STORE_PATH"] = '"/private/var/db/refract-unlockrecords"'

    work = Path(ctx.wk("securetoken"))
    objs = kcc.compile_sources([HERE / "securetoken.c", HERE / "securetoken.S"], work, defines=defines)
    slack, room = data_slack(kernel)
    code, data_size, _ = kcc.link(objs, 0xfffffff000000000, slack, symbols)
    fl, xnu = ctx.patch_reports.get("kc.firmlinks"), ctx.patch_reports.get("kc.macos_xnu")
    high = int(fl["data"], 16) if fl else slack + room
    low = int(xnu["data"], 16) + xnu["data_size"] if xnu else slack
    data_base = (high - data_size) & ~0xf
    if data_base < low:
        raise ValueError(f"SecureToken 状态 {data_size:#x} 字节放不进 __DATA 段尾（{low:#x}–{high:#x}）")
    base = allocate_prelink(kernel, len(code), near=aks_site, reach=1 << 27)
    code, _, labels = kcc.link(objs, base, data_base, symbols)
    code = bytearray(code)
    labels = {k.lstrip("_"): v for k, v in labels.items()}

    def put(label, value):
        at = labels[label] - base
        if struct.unpack_from("<I", code, at)[0] != NOP:
            raise ValueError(f"占位 {label} 不是 NOP")
        struct.pack_into("<I", code, at, value)

    put("hk_aks_orig", aks_word)
    put("hk_aks_back", isa.b(labels["hk_aks_back"], aks_site + 4))
    data = bytearray(kernel.data)
    struct.pack_into("<I", data, kernel.offset(aks_site, 4), isa.b(aks_site, labels["hk_aks"]))
    slots = []
    for sel, (fn, st_in, st_out) in APFS.items():
        entry = apfs_table + 24 * sel
        struct.pack_into("<QIIII", data, kernel.offset(entry, 24), labels[fn], 0, st_in, 0, st_out)
        slots.append(entry)
    off = kernel.offset(base, len(code))
    data[off:off + len(code)] = code
    add_slots(kernel, data, slots, sort=True)
    ctx.patch_reports["kc.securetoken"] = dict(cave=hex(base), code_size=len(code), data=hex(data_base),
                                               data_size=data_size)
    out = ctx.wk("kc.securetoken.raw")
    with open(out, "wb") as f:
        f.write(data)
    return out


class SecureToken(Patch):
    id = "kc.securetoken"
    layer = "kc"
    feature = "macos"
    after = ("kc.firmlinks", "kc.macos_xnu", "kc.apfs_container_scheme")   # 共用 __DATA 段尾；同改 prelink plist
    note = "软件 SecureToken：APFS 解锁记录与 AKS verifier（记录存 Data 卷 root-only 文件）"

    def apply(self, ctx, art):
        return build(ctx, art)
