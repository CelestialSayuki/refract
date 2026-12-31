"""nullfs：打开刚下载的应用要用（App Translocation）。macOS 内核有，iOS 内核没编进来。

带隔离标记、没被用户挪过位置的应用，系统先用 nullfs 把它镜像到随机的只读目录再打开。没有 nullfs 时挂载回 ENODEV，
访达报 -36，打不开。

代码是 xnu 的 bsd/miscfs/nullfs，见 nullfs.c。登记走 vfs_fsadd：第一个文件系统（apfs）登记时顺带登记它，编号用原来的 22。
vnode_getbackingvnode 在没有 nullfs 的内核里恒回 ENOENT，换成真的。

只用导出符号；v_op 的偏移对着内核自带的 bindfs（nullfs 的近亲，源码几乎一样）核对，所以不用按机型填地址。
"""
import struct
from pathlib import Path

from patches.lib.epitaxy import isa
from patches.lib.kernel import kcc
from patches.lib.kernel.cave import allocate_hook, allocate_prelink, allocate_section_padding
from patches.lib.kernel.step import KernelStep
from patches.system.macos12.kc.xnu.build import data_slack

HERE = Path(__file__).parent
V_OP = 0xd0
BINDFS_OPS = ("default getattr open close inactive reclaim lookup readdir readlink pathconf fsync mmap mnomap getxattr "
              "pagein read listxattr").split()
BACKING = (0xB4000041, 0xF900003F, 0x52800040, 0xD65F03C0)       # cbz x1, 1f; str xzr, [x1]; 1: mov w0, #ENOENT; ret


def _bindfs_getattr(kernel, symbols):
    """bindfs 的操作表：17 项 {操作, 函数}，按源码里的顺序。"""
    want = [symbols[f"vnop_{name}_desc"] for name in BINDFS_OPS]
    hits = []
    for seg in kernel.segs:
        blob = kernel.data[seg["fo"]:seg["fo"] + seg["fs"]]
        at = blob.find(struct.pack("<Q", want[0]))
        while at >= 0:
            if at % 8 == 0 and at + 16 * len(want) <= len(blob):
                entries = struct.unpack_from(f"<{2 * len(want)}Q", blob, at)
                if list(entries[::2]) == want:
                    hits.append(entries[3])
            at = blob.find(struct.pack("<Q", want[0]), at + 1)
    if len(hits) != 1:
        raise ValueError(f"bindfs 操作表找到 {len(hits)} 份")
    return hits[0]


def _v_op(kernel, function):
    """getattr 里的分发：ldr x8, [vp, #偏移]; ldrsw x9, [操作]; ldr x8, [x8, x9, lsl #3]。"""
    words = struct.unpack("<64I", kernel.read(function, 256))
    found = {(a >> 10 & 0xfff) * 8 for a, b, c in zip(words, words[1:], words[2:])
             if a & 0xffc0001f == 0xf9400008 and b & 0xfffffc1f == 0xb9800009 and c == 0xf8697908}
    return found


def _allocate(kernel, size, near):
    for allocate in (allocate_hook, lambda k, n: allocate_prelink(k, n, near=near, reach=1 << 27), allocate_section_padding):
        try:
            return allocate(kernel, size)
        except ValueError:
            pass
    raise ValueError("内核里没有放 nullfs 的地方")


class Nullfs(KernelStep):
    id = "kc.nullfs"
    feature = "macos"
    after = ("kc.xnu", "kc.firmlinks", "kc.securetoken")          # 共用 __DATA 段尾
    note = "nullfs：打开刚下载的应用（App Translocation）要挂它"

    def edit(self, ctx, ed):
        kernel, data = ed.kernel, ed.data
        symbols = {k.lstrip("_"): v for k, v in kernel.symbols().items()}
        words = lambda va, n: struct.unpack(f"<{n}I", kernel.read(va, 4 * n))
        fsadd, backing = symbols["vfs_fsadd"], symbols["vnode_getbackingvnode"]
        entry, = words(fsadd, 1)
        if entry & 0xffc003ff != 0xd10003ff:                      # sub sp, sp, #imm：和位置无关，可以挪走
            raise ValueError(f"vfs_fsadd 开头变了：{entry:#x}")
        if words(backing, 4) != BACKING:
            raise ValueError("vnode_getbackingvnode 不是恒回 ENOENT 的空实现")
        if (found := _v_op(kernel, _bindfs_getattr(kernel, symbols))) != {V_OP}:
            raise ValueError(f"v_op 偏移变了：{sorted(map(hex, found))}")

        objs = kcc.compile_sources([HERE / "nullfs.c", HERE / "nullfs.S"], Path(ctx.wk("nullfs")), defines={"V_OP": hex(V_OP)},
                                   cflags=("-Os", "-ffixed-x18", "-mno-outline-atomics"))
        slack, room = data_slack(kernel)
        code, size, _ = kcc.link(objs, fsadd & ~0xfff, slack, symbols)
        reports = [r for name in ("kc.securetoken", "kc.firmlinks") if (r := ctx.patch_reports.get(name))]
        xnu = ctx.patch_reports.get("kc.xnu")
        high = min([slack + room, *(int(r["data"], 16) for r in reports)])
        low = int(xnu["data"], 16) + xnu["data_size"] if xnu else slack
        data_base = (high - size) & ~0xf
        if data_base < low:
            raise ValueError(f"nullfs 状态 {size:#x} 字节放不进 __DATA 段尾（{low:#x}–{high:#x}）")
        base = _allocate(kernel, len(code), fsadd)
        code, _, labels = kcc.link(objs, base, data_base, symbols)
        code = bytearray(code)
        labels = {k.lstrip("_"): v for k, v in labels.items()}
        kcc.fill(code, base, labels, {"hk_fsadd_orig": entry, "hk_fsadd_back": isa.b(labels["hk_fsadd_back"], fsadd + 4)})

        offset = kernel.offset(base, len(code))
        if any(data[offset:offset + len(code)]):
            raise ValueError("cave 区域不是全零")
        data[offset:offset + len(code)] = code
        struct.pack_into("<I", data, kernel.offset(fsadd, 4), isa.b(fsadd, labels["hk_fsadd"]))
        struct.pack_into("<I", data, kernel.offset(backing, 4), isa.b(backing, labels["refract_vnode_getbackingvnode"]))
        return dict(cave=hex(base), code_size=len(code), data=hex(data_base), data_size=size)
