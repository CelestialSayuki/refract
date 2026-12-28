"""运行时 paleinfo：在 AMFI 的私有 policy syscall 上加选择子 0x1000（15/16 共用）。

只导出元数据，不给内核读写：代码按自身 PC 减未滑动地址得 kslide，核对运行时内核 Mach-O 头，root 才放行，
copyout 48 字节 paleinfo v2。其余选择子执行原入口指令后跳回入口 +4。
"""
from pathlib import Path
import struct

from core.assembly import assemble_labels
from core.jailbreak_mode import selected_mode
from patches.lib.kernel.cave import allocate_prelink
from patches.lib.kernel.image import Editor, Kernel, write_output
from patches.lib.kernel.step import KernelStep
from patches.lib.epitaxy import isa

SOURCE = Path(__file__).with_suffix(".S")
AMFI = "com.apple.driver.AppleMobileFileIntegrity"
ROOTFUL, ROOTLESS = 0x81, 0x82
# 处理函数（只接受 0x5a..0x64）的 (入口第一条, 选择子判断离入口的距离, 判断里的指令；None 是随版本变的 b.gt)
ENTRIES = {
    "ios15": (0xd10403ff, 0x28, (0x51016828, 0x7100291f)),              # sub w8, w1, #0x5a; cmp w8, #0xa
    "ios16": (0xd102c3ff, 0x38, (0x7101783f, None, 0x7101683f)),        # cmp w1, #0x5e; b.gt; cmp w1, #0x5a
    "ios17": (0xd10343ff, 0x38, (0x7101783f, None, 0x71017c3f)),        # cmp w1, #0x5e; b.le; cmp w1, #0x5f
}


def _entry(kernel, version):
    prologue, at, pattern = ENTRIES[version]
    text = next(s for s in kernel.ksegments(AMFI) if s["name"] == "__TEXT_EXEC")
    words = struct.unpack(f"<{text['fs'] // 4}I", kernel.read(text["vm"], text["fs"] & ~3))
    hits = [i for i in range(len(words) - len(pattern))
            if all(want is None or words[i + k] == want for k, want in enumerate(pattern))]
    if len(hits) != 1:
        raise ValueError(f"AMFI policy syscall 选择子判断应唯一，找到 {len(hits)} 处")
    return text["vm"] + 4 * hits[0] - at, prologue


def build(source, work, version, rootdev, mode):
    ed = Editor(Kernel(source))
    entry, prologue = _entry(ed.kernel, version)
    code, labels = assemble_labels(SOURCE, work)
    base = allocate_prelink(ed.kernel, len(code))
    symbols = ed.kernel.symbols()
    struct.pack_into("<I", code, labels["paleinfo_native"], prologue)
    isa.fix(code, labels, "paleinfo_resume", base, entry + 4, isa.b)
    for label, name in (("paleinfo_cred_get", "kauth_cred_get"), ("paleinfo_is_root", "kauth_cred_issuser"),
                        ("paleinfo_copyout", "copyout")):
        isa.fix(code, labels, label, base, symbols["_" + name])
    struct.pack_into("<Q", code, labels["paleinfo_unslid_cave"], base)
    struct.pack_into("<Q", code, labels["paleinfo_flags"], ROOTFUL if mode == "rootful" else ROOTLESS)
    at = labels["paleinfo_rootdev"]
    code[at:at + 16] = rootdev.encode().ljust(16, b"\0")
    ed.place(base, code)
    ed.write(entry, prologue, isa.b(entry, base))
    return dict(rootdev=rootdev, hook=hex(entry), caves=ed.caves,
                output_kernel=write_output(work, "kc.paleinfo.raw", ed.data))


class PaleinfoRuntime(KernelStep):
    id = "kc.paleinfo_runtime"
    feature = "palera1n"
    versions = ("ios15", "ios16")
    after = ("kc.boot_volumes", "kc.legacy_sep", "kc.rtbuddy_legacy", "kc.touchid")
    note = "AMFI 私有调用 0x1000 导出 paleinfo（只有 kbase / kslide，不给内核读写）"

    def build(self, ctx, source, work):
        rootdev = f"{ctx.t.get('root_device', 'disk0s1s')}{ctx.t['mounts']['system_b']}"
        return build(source, work, ctx.t["version"], rootdev, selected_mode(ctx.t))
