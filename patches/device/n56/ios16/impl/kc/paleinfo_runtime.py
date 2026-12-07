"""20M73 运行时 paleinfo：照 15（patches/device/n56/ios15/impl/kc/paleinfo_runtime）在 AMFI 私有 policy syscall 上加 0x1000。

载荷与 15 同一份汇编（只导出元数据，不给内核读写）：按自身 PC 减未滑动的洞地址得 kslide，核对运行时
内核 Mach-O 头，root 才放行，copyout 48 字节 paleinfo v2。其余选择子执行原入口指令后跳回入口+4。
16 的处理函数（0x5a..0x64，默认 ENOSYS）入口是 sub sp,sp,#0xb0，选择子判断是 cmp w1,#0x5e / b.gt / cmp w1,#0x5a，
不再是 15 的 sub w8,w1,#0x5a。kc_expand 只挪 __PRELINK_TEXT，AMFI 代码与内核符号地址不变。
rootdev 用 16 的卷名 disk1sN（DT 已由 dt.xnu22 改名）。
build(input, work, system_slice, flags) -> report["output_kernel"]。
"""
import hashlib
import json
import struct
from pathlib import Path

from core.assembly import assemble
from patches.device.n56.impl.common.macho import Kernel
from .sep_support import allocate, branch

SOURCE = Path(__file__).resolve().parents[3] / "ios15/impl/kc/paleinfo_runtime.S"
SELECTOR = 0x1000
AMFI = "com.apple.driver.AppleMobileFileIntegrity"
# entry+0x38：cmp w1,#0x5e; b.gt …; cmp w1,#0x5a（b.gt 偏移不同版本会变，只认前后两条）
RANGE_AT = 0x38
PROLOGUE = 0xd102c3ff                        # sub sp, sp, #0xb0


def _entry(kernel):
    text = next(s for s in kernel.ksegments(AMFI) if s["name"] == "__TEXT_EXEC")
    code = kernel.read(text["vm"], text["fs"])
    hits = [i for i in range(0, len(code) - 12, 4)
            if code[i:i + 4] == bytes.fromhex("3f780171") and code[i + 8:i + 12] == bytes.fromhex("3f680171")]
    if len(hits) != 1:
        raise ValueError(f"AMFI policy syscall 选择子判断应唯一，找到 {len(hits)} 处")
    entry = text["vm"] + hits[0] - RANGE_AT
    if struct.unpack("<I", kernel.read(entry, 4))[0] != PROLOGUE:
        raise ValueError("AMFI policy syscall 入口不是 sub sp,sp,#0xb0")
    return entry


def build(input_path, work, system_slice, flags=0x82):
    if isinstance(system_slice, bool) or not 4 <= int(system_slice) <= 100:
        raise ValueError("paleinfo 需要 System 卷编号（>=4）")
    if flags not in (0x81, 0x82):
        raise ValueError("paleinfo flags 只能是 rootful 0x81 / rootless 0x82")
    work = Path(work)
    work.mkdir(parents=True, exist_ok=True)
    kernel = Kernel(input_path)
    entry = _entry(kernel)
    raw, labels = assemble(SOURCE, work / "paleinfo-runtime.o")
    raw = bytearray(raw)
    base = allocate(kernel, len(raw))
    symbols = kernel.symbols()
    calls = {name: symbols["_" + name] for name in ("copyout", "kauth_cred_get", "kauth_cred_issuser")}
    for label, word in [("paleinfo_native", PROLOGUE),
                        ("paleinfo_resume", branch(base + labels["paleinfo_resume"], entry + 4)),
                        ("paleinfo_cred_get", branch(base + labels["paleinfo_cred_get"], calls["kauth_cred_get"], True)),
                        ("paleinfo_is_root", branch(base + labels["paleinfo_is_root"], calls["kauth_cred_issuser"], True)),
                        ("paleinfo_copyout", branch(base + labels["paleinfo_copyout"], calls["copyout"], True))]:
        if struct.unpack_from("<I", raw, labels[label])[0] != 0xd503201f:
            raise ValueError(f"paleinfo 占位不是 NOP: {label}")
        struct.pack_into("<I", raw, labels[label], word)
    struct.pack_into("<Q", raw, labels["paleinfo_unslid_cave"], base)
    struct.pack_into("<Q", raw, labels["paleinfo_flags"], flags)
    rootdev = f"disk1s{int(system_slice)}"
    raw[labels["paleinfo_rootdev"]:labels["paleinfo_rootdev"] + 16] = rootdev.encode().ljust(16, b"\0")
    data = bytearray(kernel.data)
    at = kernel.offset(base, len(raw))
    data[at:at + len(raw)] = raw
    hook = struct.pack("<I", branch(entry, base))
    data[kernel.offset(entry, 4):kernel.offset(entry, 4) + 4] = hook
    output = work / "kc.paleinfo.raw"
    output.write_bytes(data)
    report = dict(patch="kc.paleinfo_runtime", selector=SELECTOR, user_api='__mac_syscall("AMFI", 0x1000, buf48)',
                  flags=hex(flags), rootdev=rootdev, hook=hex(entry), cave=hex(base), size=len(raw),
                  calls={n: hex(a) for n, a in calls.items()}, sha256=hashlib.sha256(raw).hexdigest(),
                  output_kernel=str(output))
    (work / "paleinfo-runtime.report.json").write_text(json.dumps(report, indent=2) + "\n")
    return report
