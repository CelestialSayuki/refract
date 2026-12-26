"""20H392 的 panic 头在 v2 末尾追加了字段，原机读取正文时按头内偏移寻址。"""
from struct import pack

from core import log
from patches.lib.kernel import Kernel


def writers(kernel, version, pointer_offset):
    text = next(s for seg in kernel.segs if seg["name"] == "__TEXT_EXEC"
                for s in seg["sections"] if s["name"] == "__text")
    code = kernel.read(text["addr"], text["size"])
    # 普通和嵌套 panic 都先写 FUNK，再取头指针，最后写 eph_version (+8)。
    # 两个版本的全局指针位置不同，不能把原机的 LDR 一起搬过来。
    sites = []
    for magic_reg, base, ptr, reg in ((11, 10, 9, 10), (10, 8, 8, 9)):
        pattern = pack("<6I", 0x52800000 | (0x4E4B << 5) | magic_reg,
                       0x72A00000 | (0x4655 << 5) | magic_reg,
                       0xB9000000 | (base << 5) | magic_reg,
                       0xF9400000 | ((pointer_offset // 8) << 10) | (9 << 5) | ptr,
                       0x52800000 | (version << 5) | reg,
                       0xB9000800 | (ptr << 5) | reg)
        start = code.find(pattern)
        if start < 0 or start % 4 or code.find(pattern, start + 1) >= 0:
            raise ValueError(f"无法定位 v{version} panic 头写入点 w{reg}")
        sites.append(kernel.offset(text["addr"] + start + 16, 4))
    return sites


def adapt(host, native):
    data = bytearray(host.data)
    for dst, src in zip(writers(host, 4, 0x468), writers(native, 2, 0x998)):
        # 只取原机的版本常量。正文、栈快照、偏移及后续 CRC 计算沿用目标内核。
        data[dst:dst + 4] = native.data[src:src + 4]
    return data


def apply(ctx, art, patch_id):
    try:
        data = adapt(Kernel(art), Kernel(ctx.driver_work / "n66.raw"))
    except ValueError as exc:
        log.die(f"N66 panic 日志适配失败：{exc}")
    out = ctx.driver_work / "panic_log.raw"
    out.write_bytes(data)
    ctx.patch_reports[patch_id] = {"header_version": 2, "original_version": 4}
    return out
