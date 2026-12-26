"""软件 SecureToken 的内核侧（逻辑见 securetoken.c，跳板见 securetoken.S，协议依据见 kc/securetoken.py）。

- apfs：AppleAPFSUserClient 分发表（__PLK_DATA_CONST，每项 24 字节）的空项填上新函数，尺寸照 macOS apfs.kext；
  新函数指针要登记进 _PrelinkLinkKASLROffsets，否则开机加滑动时不改它们。
- AppleKeyStore：AppleKeyStoreUserClient::externalMethod 首条 `sub sp, sp, #0x190` 换成跳到 _hk_aks。
- 可写状态（一把锁的指针）放 __DATA 段尾：kc.macos_xnu 从空闲区开头放，kc.firmlinks 从末尾往前放，这里紧挨 firmlinks 之下。
地址是 iPadOS 15.8.8 19H422 J81 内核未滑动的 VA，构建时逐字核对。
"""
import struct
from pathlib import Path

from core.patch import Patch
from patches.lib.epitaxy import isa
from patches.lib.epitaxy.emit import add_slots
from patches.lib.kernel import kcc
from patches.lib.kernel.cave import allocate_prelink
from patches.lib.kernel.image import Kernel
from patches.system.macos12.impl.kc.xnu.build import data_slack

HERE = Path(__file__).parent
NOP = 0xd503201f
AKS_SITE, AKS_WORD = 0xfffffff0065fb798, 0xd10643ff          # sub sp, sp, #0x190
APFS_TABLE, APFS_MAX = 0xfffffff006f48978, 0x3e               # externalMethod 里 cmp w23, #0x3e
VARIABLE = 0xffffffff                                          # kIOUCVariableStructureSize
# selector: (函数, structIn 尺寸, structOut 尺寸)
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
    kernel = Kernel(art)
    word = lambda va: struct.unpack_from("<I", kernel.data, kernel.offset(va, 4))[0]
    if word(AKS_SITE) != AKS_WORD:
        raise ValueError("AppleKeyStoreUserClient::externalMethod 入口指令不符")
    for sel in APFS:
        if sel > APFS_MAX or any(kernel.data[kernel.offset(APFS_TABLE + 24 * sel, 24):][:24]):
            raise ValueError(f"apfs 分发表 {sel:#x} 不是空项")
    symbols = {k.lstrip("_"): v for k, v in kernel.symbols().items()}
    missing = [n for n in KPI if n not in symbols]
    if missing:
        raise ValueError(f"内核缺符号: {', '.join(missing)}")

    work = Path(ctx.wk("securetoken"))
    objs = kcc.compile_sources([HERE / "securetoken.c", HERE / "securetoken.S"], work)
    slack, room = data_slack(kernel)
    code, data_size, _ = kcc.link(objs, 0xfffffff000000000, slack, symbols)
    fl, xnu = ctx.patch_reports.get("kc.firmlinks"), ctx.patch_reports.get("kc.macos_xnu")
    top = int(fl["data"], 16) if fl else slack + room
    low = int(xnu["data"], 16) + xnu["data_size"] if xnu else slack
    data_base = (top - data_size) & ~0xf
    if data_base < low:
        raise ValueError(f"SecureToken 状态 {data_size:#x} 字节放不进 __DATA 段尾")
    base = allocate_prelink(kernel, len(code), near=AKS_SITE, reach=1 << 27)
    code, _, labels = kcc.link(objs, base, data_base, symbols)
    code = bytearray(code)
    labels = {k.lstrip("_"): v for k, v in labels.items()}

    def put(label, value):
        at = labels[label] - base
        if struct.unpack_from("<I", code, at)[0] != NOP:
            raise ValueError(f"占位 {label} 不是 NOP")
        struct.pack_into("<I", code, at, value)

    put("hk_aks_orig", AKS_WORD)
    put("hk_aks_back", isa.b(labels["hk_aks_back"], AKS_SITE + 4))
    data = bytearray(kernel.data)
    struct.pack_into("<I", data, kernel.offset(AKS_SITE, 4), isa.b(AKS_SITE, labels["hk_aks"]))
    slots = []
    for sel, (fn, st_in, st_out) in APFS.items():
        entry = APFS_TABLE + 24 * sel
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
    """软件 SecureToken：补 APFS 解锁记录 selector 与 AppleKeyStore FileVault verifier selector。

    opendirectoryd 的 PlistFile 建 SecureToken：AKS 0x54/0x11 查 owner → 0x4c 建 verifier → 0x4a 建 access token（写
    /var/db/secureaccesstoken.plist）→ APFS SetUnlockRecord（sel 0x10）→ GetVEKState（0x13）；登录/认证时
    GetUnlockRecord（0x0d）+ AKS 0x4b 验口令；改密码 0x4d 换包；删用户 RemoveUnlockRecord（0x11）。
    iOS 内核两边都在入口拒绝（apfs 分发表空项 EINVAL、AKS 门控 default e00002c2），这里补软件实现：
    记录存 Data 卷 /private/var/db/refract-unlockrecords（root 0600），verifier = 盐 + PBKDF2-HMAC-SHA256，
    不碰卷 keybag、不绑定真卷密钥（做不了 FileVault 与启动前解锁）。
    """
    id = "kc.securetoken"
    layer = "kc"
    feature = "macos"
    requires = ("kc.j81_clean",)
    after = ("kc.firmlinks", "kc.macos_xnu", "kc.apfs_container_scheme")   # 共用 __DATA 段尾；同改 prelink plist
    note = "软件 SecureToken：APFS 解锁记录与 AKS verifier（记录存 Data 卷 root-only 文件）"

    def apply(self, ctx, art):
        return build(ctx, art)
