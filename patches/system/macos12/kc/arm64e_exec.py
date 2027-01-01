"""arm64e 程序在 A7/A8 上能直接运行（系统更新、应用更新装下来的都是 arm64e）。

内核 grade_binary 在 V8 主机上给 arm64e 切片打 0 分，exec 报 EBADARCH。改成打 8 分（低于 arm64 的 9、10，
胖二进制仍优先 arm64）。运行时的指针认证指令由 kc.lse_emul 在第一次陷入时原地换成普通指令。
"""
from patches.lib.kernel.step import KernelStep
from patches.system.macos12.kc import _sites

OLD = (0x7100003F, 0x52800128, 0x1A9F0108, 0x7100043F, 0x52800149, 0x1A880120, 0xD65F03C0)
NEW = (0x7100083F,              # cmp w1, #2          子类型 0 ALL、1 V8、2 arm64e
       0x54000148,              # b.hi 返回 0
       0x52811528,              # mov w8, #0x8a9      每个子类型一个半字节：9、10、8
       0x531E7429,              # lsl w9, w1, #2
       0x1AC92508,              # lsr w8, w8, w9
       0x12000D00,              # and w0, w8, #0xf
       0xD65F03C0)              # ret


class Arm64eExec(KernelStep):
    id = "kc.arm64e_exec"
    feature = "macos"
    note = "arm64e 程序可直接运行（grade_binary 接受 arm64e）"

    def edit(self, ctx, ed):
        site = _sites.load(ctx, "ARM64E_GRADE")
        for i, (old, new) in enumerate(zip(OLD, NEW)):
            ed.write(site + 4 * i, old, new)
